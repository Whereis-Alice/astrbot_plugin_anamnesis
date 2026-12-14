"""Route-level validation and failure isolation for runtime page APIs."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import quote

import pytest
from astrbot_plugin_anamnesis.core.page_api import PluginPageApi
from quart import Quart


def make_api(*, grants=None, available=True, enabled=True, registered=True):
    runtime = SimpleNamespace(summary_status=Mock(return_value=[{"operation_id": "op-1", "status": "running"}]),
                              request_summary=AsyncMock(return_value={"operation_id": "op-2", "status": "queued"}))
    recall = SimpleNamespace(get_recall_traces=Mock(return_value=[{"id": 1, "status": "injected"}]))
    read_service = SimpleNamespace(registered=registered,
                                   list_grants=AsyncMock(return_value=grants or []),
                                   issue=AsyncMock(return_value={"id": "grant-1", "grant": "grant-1.secret"}),
                                   revoke=AsyncMock(return_value={"revoked": True}))
    service = SimpleNamespace(provide=Mock()) if available else SimpleNamespace()
    plugin = SimpleNamespace(
        event_handler=SimpleNamespace(summary_runtime=runtime, _memory_recall=recall),
        plugin_read_service=read_service,
        config_manager=SimpleNamespace(get=Mock(return_value=enabled)),
        context=SimpleNamespace(service=service),
    )
    api = PluginPageApi(plugin)
    api._ensure_plugin_ready = AsyncMock(return_value=({}, None))
    app = Quart(__name__)
    for index, (path, (method, action)) in enumerate({
        "runtime/status": ("GET", "status"),
        "runtime/summary": ("POST", "summary"),
        "runtime/summary/status": ("GET", "summary_status"),
        "runtime/traces": ("GET", "traces"),
        "runtime/grants": ("POST", "grant"),
        "runtime/grants/revoke": ("POST", "revoke"),
    }.items()):
        async def endpoint(action=action):
            return await api.runtime_request(action)
        app.add_url_rule("/page/" + path, endpoint="runtime_" + str(index), view_func=endpoint, methods=[method])
    return api, app.test_client()


@pytest.mark.asyncio
async def test_status_keeps_summary_and_traces_visible_when_grant_store_is_corrupt():
    api, client = make_api()
    api.plugin.plugin_read_service.list_grants.side_effect = ValueError("invalid grant store")

    response = await (await client.get("/page/runtime/status")).get_json()

    assert response["status"] == "ok"
    assert response["data"]["summary_jobs"] == [{"operation_id": "op-1", "status": "running"}]
    assert response["data"]["recall_traces"] == [{"id": 1, "status": "injected"}]
    assert response["data"]["service"]["grants"] == []
    assert response["data"]["service"]["error"]

    api.plugin.event_handler.summary_runtime.summary_status.side_effect = RuntimeError("summary storage failed")
    response = await (await client.get("/page/runtime/status")).get_json()
    assert response["status"] == "ok"
    assert response["data"]["summary_jobs"] == []
    assert response["data"]["recall_traces"] == [{"id": 1, "status": "injected"}]
    assert response["data"]["summary_error"]

    api.plugin.event_handler.summary_runtime.summary_status.side_effect = None
    api.plugin.event_handler._memory_recall.get_recall_traces.side_effect = RuntimeError("trace store failed")
    response = await (await client.get("/page/runtime/status")).get_json()
    assert response["status"] == "ok"
    assert response["data"]["summary_jobs"] == [{"operation_id": "op-1", "status": "running"}]
    assert response["data"]["recall_traces"] == []
    assert response["data"]["recall_error"]


@pytest.mark.asyncio
async def test_status_only_lists_public_grant_fields_and_skips_service_when_unavailable():
    grant = {"id": "g1", "origin": "qq:GroupMessage:123", "persona_id": "p1",
             "label": "dashboard", "background": False, "created_at": 10, "expires_at": 20,
             "token_hash": "never expose", "grant": "never expose"}
    api, client = make_api(grants=[grant])
    response = await (await client.get("/page/runtime/status")).get_json()
    assert response["data"]["service"]["grants"] == [{key: grant[key] for key in
        ("id", "origin", "persona_id", "label", "background", "created_at", "expires_at")}]

    api, client = make_api(available=False)
    response = await (await client.get("/page/runtime/status")).get_json()
    assert response["status"] == "ok"
    assert response["data"]["service"]["available"] is False
    assert response["data"]["service"]["grants"] == []
    api.plugin.plugin_read_service.list_grants.assert_not_awaited()


@pytest.mark.asyncio
async def test_summary_accepts_exact_fields_and_rejects_invalid_session_or_count():
    api, client = make_api()
    response = await (await client.post("/page/runtime/summary", json={"session_id": "qq:GroupMessage:42", "message_count": 12})).get_json()
    assert response["status"] == "ok"
    api.plugin.event_handler.summary_runtime.request_summary.assert_awaited_once_with("qq:GroupMessage:42", 12)

    for payload in (
        {"session_id": "  qq:GroupMessage:42"},
        {"session_id": "qq:GroupMessage:42", "message_count": True},
        {"session_id": "qq:GroupMessage:42", "message_count": 1},
        {"session_id": "qq:GroupMessage:42", "message_count": 10001},
        [],
    ):
        failed = await (await client.post("/page/runtime/summary", json=payload)).get_json()
        assert failed["status"] == "error"
    api.plugin.event_handler.summary_runtime.request_summary.assert_awaited_once()


@pytest.mark.asyncio
async def test_summary_status_and_traces_validate_query_limits_and_forward_exact_scope():
    api, client = make_api()
    response = await (await client.get("/page/runtime/summary/status?operation_id=op-1&session_id=qq%3AGroupMessage%3A1")).get_json()
    assert response["status"] == "ok"
    api.plugin.event_handler.summary_runtime.summary_status.assert_called_once_with(
        "op-1", session_id="qq:GroupMessage:1")
    for query in ("limit=0", "limit=501", "limit=-1", "limit=1.5", "limit=" + quote("١")):
        failed = await (await client.get("/page/runtime/traces?" + query)).get_json()
        assert failed["status"] == "error"
    response = await (await client.get("/page/runtime/traces?session_id=qq%3AGroupMessage%3A2&limit=125")).get_json()
    assert response["status"] == "ok"
    api.plugin.event_handler._memory_recall.get_recall_traces.assert_called_once_with("qq:GroupMessage:2", 125)
    assert (await (await client.get("/page/runtime/summary/status")).get_json())["status"] == "error"


@pytest.mark.asyncio
async def test_grant_and_revoke_validate_types_before_mutating_service():
    api, client = make_api()
    valid = {"origin": "qq:GroupMessage:42", "persona_id": "p1", "label": "test",
             "lifetime_days": 30, "background": True}
    response = await (await client.post("/page/runtime/grants", json=valid)).get_json()
    assert response["status"] == "ok"
    assert response["data"]["grant"] == "grant-1.secret"
    api.plugin.plugin_read_service.issue.assert_awaited_once_with(
        valid["origin"], valid["persona_id"], label="test", lifetime_days=30, background=True)

    for patch in ({"lifetime_days": True}, {"lifetime_days": 366}, {"background": "yes"},
                  {"label": "x" * 101}, {"persona_id": "[%None]"}, {"persona_id": " p1"},
                  {"origin": "*:*:*"}, {"origin": " qq:GroupMessage:42"}):
        payload = {**valid, **patch}
        failed = await (await client.post("/page/runtime/grants", json=payload)).get_json()
        assert failed["status"] == "error"
    api.plugin.plugin_read_service.issue.assert_awaited_once()

    response = await (await client.post("/page/runtime/grants/revoke", json={"grant_id": "grant-1"})).get_json()
    assert response["data"] == {"revoked": True}
    api.plugin.plugin_read_service.revoke.assert_awaited_once_with("grant-1")
    for payload in ({}, {"grant_id": " "}, {"grant_id": 1}):
        failed = await (await client.post("/page/runtime/grants/revoke", json=payload)).get_json()
        assert failed["status"] == "error"
    api.plugin.plugin_read_service.revoke.assert_awaited_once()


@pytest.mark.asyncio
async def test_read_service_manager_errors_are_reported_without_leaking_exception_details():
    api, client = make_api()
    api.plugin.plugin_read_service.issue.side_effect = OSError("secret disk path")
    response = await (await client.post("/page/runtime/grants", json={
        "origin": "qq:GroupMessage:42", "persona_id": "p1"})).get_json()
    assert response == {"status": "error", "message": "操作失败，请查看插件日志"}

\n