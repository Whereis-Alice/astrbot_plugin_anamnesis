"""Regression coverage for the authenticated diagnostics page and its data sources."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiosqlite
import pytest
from astrbot_plugin_anamnesis.core.base.config_manager import ConfigManager
from astrbot_plugin_anamnesis.core.event_handler_modules.recall_runtime import (
    RecallRuntime,
)
from astrbot_plugin_anamnesis.core.page_api import PAGE_API_PREFIX, PluginPageApi
from astrbot_plugin_anamnesis.core.page_api_modules.diagnostics_handler import (
    DiagnosticsHandler,
)
from astrbot_plugin_anamnesis.core.page_api_modules.utils import PageApiUtils
from astrbot_plugin_anamnesis.core.plugin_initializer import PluginInitializer
from astrbot_plugin_anamnesis.core.plugin_read_service import PluginReadService
from astrbot_plugin_anamnesis.core.processors.memory_processor import MemoryProcessor
from quart import Quart

pytestmark = pytest.mark.asyncio


async def _engine(tmp_path, records):
    path = tmp_path / "诊断 #1.db"
    async with aiosqlite.connect(str(path)) as db:
        await db.execute(
            "CREATE TABLE documents(id INTEGER PRIMARY KEY, text TEXT, metadata TEXT)"
        )
        await db.executemany(
            "INSERT INTO documents(text,metadata) VALUES ('memory', ?)",
            [
                (json.dumps(meta) if isinstance(meta, dict) else meta,)
                for meta in records
            ],
        )
        await db.commit()
    return SimpleNamespace(db_path=str(path))


def _client(engine, runtime=None, processor=None, service=None):
    app = Quart(__name__)

    def register(path, handler, methods, desc):
        app.add_url_rule(path, endpoint=path, view_func=handler, methods=methods)

    plugin = SimpleNamespace(
        context=SimpleNamespace(register_web_api=register),
        event_handler=SimpleNamespace(
            summary_runtime=None,
            _memory_recall=SimpleNamespace(
                _recall_runtime=runtime,
                get_recall_traces=runtime.traces if runtime else None,
            ),
        ),
        plugin_read_service=service,
    )
    api = PluginPageApi(plugin)
    api._ensure_plugin_ready = AsyncMock(
        return_value=({"memory_engine": engine, "memory_processor": processor}, None)
    )
    api.register_routes()
    client = app.test_client()

    async def get(route):
        response = await client.get(f"{PAGE_API_PREFIX}/{route}")
        assert response.status_code == 200
        return await response.get_json()

    return get


async def test_channels_count_sources_not_private_chats_and_page_with_exact_totals(
    tmp_path,
):
    engine = await _engine(
        tmp_path,
        [
            {
                "session_id": "qq:GroupMessage:888_123",
                "status": "active",
                "create_time": 100,
            },
            {
                "session_id": "livingmemory:global",
                "source_group": "qq:GroupMessage:123",
                "source_group_name": "Coding",
                "create_time": 200,
            },
            {
                "session_id": "qq:GroupMessage:123",
                "status": "archived",
                "create_time": 300,
            },
            {"session_id": "livingmemory:channel:telegram:-1", "create_time": 90},
            {"session_id": "qq:FriendMessage:123", "create_time": 500},
            {"session_id": "qq:GroupMessage:not-a-source", "source_group": None},
            "corrupt metadata",
        ],
    )
    get = _client(engine)
    result = (await get("channels?limit=1"))["data"]
    assert result["total"] == 2 and result["has_more"]
    assert result["channels"] == [
        {
            "scope": "qq:GroupMessage:123",
            "group": "qq:GroupMessage:123",
            "platform": "qq",
            "channel_id": "123",
            "group_name": "Coding",
            "memory_count": 2,
            "latest_create_time": 200,
        }
    ]
    assert (await get("channels?q=CODING"))["data"]["total"] == 1
    second = (await get("channels?offset=1"))["data"]
    assert not second["has_more"] and second["channels"][0]["group"] is None
    assert second["channels"][0]["channel_id"] == "-1"
    assert (await get("channels?offset=10"))["data"] == {
        "channels": [],
        "total": 2,
        "has_more": False,
    }
    assert (await get("channels?limit=x"))["status"] == "error"


async def test_errors_mask_storage_path_and_do_not_create_a_database(tmp_path):
    missing = tmp_path / "private.db"
    get = _client(SimpleNamespace(db_path=str(missing)))
    for route in ("channels", "memories/lineage?id=1", "usage"):
        payload = await get(route)
        assert payload["status"] == "error"
        assert missing.name not in str(payload)
    assert not missing.exists()


async def test_trace_visibility_and_lineage_resilient_to_cycles_and_missing_graph(
    tmp_path,
):
    engine = await _engine(
        tmp_path,
        [
            {
                "superseded_by": 2,
                "previous_id": 8,
                "consolidated_from": [6, "7", None],
                "extra": "secret",
            },
            {"superseded_by": 1},
        ],
    )
    engine.get_memory_source = AsyncMock(return_value=[{"content": "retained source"}])
    engine.graph_store = SimpleNamespace(
        get_subgraph_for_memories=AsyncMock(side_effect=OSError)
    )
    config = {"recall_engine.trace_max_entries": 10}
    runtime = RecallRuntime(config)
    runtime.record(
        {"id": "a", "session_id": "s", "injected_ids": [1], "query": "private query"}
    )
    runtime.record({"id": "b", "session_id": "other", "candidates": [{"id": 2}]})
    get = _client(engine, runtime)
    details = (await get("runtime/traces?session_id=s&details=1"))["data"]
    assert (
        details["enabled"]
        and details["max_entries"] == 10
        and details["total_records"] == 1
    )
    assert details["traces"] == (await get("runtime/traces?session_id=s"))["data"]
    result = (await get("memories/lineage?id=1"))["data"]
    assert result["sources"]["count"] == 1 and result["graph"] is None
    assert (
        result["links"]["consolidated_from"] == [6, 7]
        and result["links"]["previous_id"] == 8
    )
    assert [row["id"] for row in result["supersedes"]["chain"]] == [1, 2]
    assert [row["id"] for row in result["traces"]] == ["a"]
    assert "secret" not in str(result) and "private query" not in str(result)
    for bad in ("-1", "", "3", "9999999999999999999999999"):
        assert (await get("memories/lineage?id=" + bad))["status"] == "error"
    config["recall_engine.trace_enabled"] = False
    assert not (await get("runtime/traces?details=1"))["data"]["enabled"]
    assert (await get("memories/lineage?memory_id=1"))["data"]["traces"] == []


async def test_audit_is_bounded_ephemeral_and_does_not_include_secrets(tmp_path):
    plugin = SimpleNamespace(
        _data_dir=tmp_path,
        _terminating=False,
        initializer=SimpleNamespace(is_initialized=True),
        config_manager={"plugin_service.enabled": True},
    )
    service = PluginReadService(plugin)
    service.registered = True
    get = _client(None, service=service)
    new = await service.issue("qq:GroupMessage:1", "p", label="sensitive")
    with pytest.raises(PermissionError):
        await service.search("sensitive", grant="sensitive.invalid")
    await service.revoke(new["id"])
    data = (await get("external/audit"))["data"]
    assert [row["action"] for row in data["records"]] == ["revoke", "search", "issue"]
    assert data["records"][1]["status"] == "denied"
    assert new["grant"] not in str(data) and "sensitive" not in str(data)
    for _ in range(210):
        service._record_action("recent", new["id"])
    assert (await get("external/audit?limit=999"))["data"]["total"] == 200
    assert (await get("external/audit?limit=x"))["status"] == "error"
    assert PluginReadService(plugin).recent_audit() == []


async def test_usage_records_actual_provider_and_never_counts_failed_calls():
    primary = SimpleNamespace(
        provider_config={"id": "main"}, text_chat=AsyncMock(side_effect=RuntimeError)
    )
    backup = SimpleNamespace(
        provider_config={"id": "backup"},
        text_chat=AsyncMock(
            return_value=SimpleNamespace(
                completion_text="ok",
                usage=SimpleNamespace(input_other=4, input_cached=2, output=3),
            )
        ),
    )
    context = SimpleNamespace(
        get_provider_by_id=Mock(side_effect={"main": primary, "backup": backup}.get)
    )
    processor = MemoryProcessor(
        context,
        "main",
        config={
            "llm_fallback_provider_ids": ["main", "backup"],
            "llm_call_timeout_seconds": 2,
        },
    )
    assert await processor._call_llm_with_retry("prompt", "system") == "ok"
    assert primary.text_chat.await_count == 1 and backup.text_chat.await_count == 1
    result = (await _client(None, processor=processor)("usage"))["data"]
    assert result["timeout_seconds"] == 2
    assert result["usage"] == {
        "calls": 1,
        "providers": {"backup": 1},
        "input_tokens": 6,
        "output_tokens": 3,
        "total_tokens": 9,
        "estimated_calls": 0,
        "fallback_calls": 1,
    }
    result["usage"]["providers"].clear()
    assert processor.usage_metrics.snapshot()["providers"] == {"backup": 1}


@pytest.mark.parametrize(
    "usage,expected,estimated",
    [
        ({"prompt_tokens": 3, "completion_tokens": 4}, 7, 0),
        ({"input_tokens": 10, "output_tokens": 1}, 11, 0),
        ({"input": 21, "output": 5}, 26, 0),
        ({"total_tokens": 28}, 28, 0),
        ({"prompt_tokens": float("nan")}, 5, 1),
        (None, 5, 1),
    ],
)
async def test_stream_usage_is_only_recorded_once(usage, expected, estimated):
    async def stream(**kwargs):
        yield SimpleNamespace(
            is_chunk=True, completion_text="p", usage={"total_tokens": 3000}
        )
        yield SimpleNamespace(is_chunk=False, completion_text="ok", usage=usage)

    processor = MemoryProcessor(
        llm_provider=SimpleNamespace(text_chat_stream=stream),
        config={"llm_stream_mode": "always"},
    )
    assert await processor._call_llm_with_retry("abcd", "efgh") == "ok"
    data = DiagnosticsHandler(PageApiUtils()).usage(processor)["data"]
    assert data["usage"]["calls"] == 1
    assert data["usage"]["total_tokens"] == expected
    assert data["usage"]["estimated_calls"] == estimated
    assert data["timeout_seconds"] is None and data["fallback_provider_ids"] == []


async def test_timeout_advances_to_opted_in_provider_and_cancellation_stops_chain():
    async def slow(**kwargs):
        await asyncio.sleep(30)

    primary = SimpleNamespace(
        provider_config={"id": "p"}, text_chat=AsyncMock(side_effect=slow)
    )
    backup = SimpleNamespace(
        provider_config={"id": "b"},
        text_chat=AsyncMock(return_value=SimpleNamespace(completion_text="ok")),
    )
    context = SimpleNamespace(get_provider_by_id=Mock(return_value=backup))
    processor = MemoryProcessor(
        context,
        primary,
        config={
            "llm_fallback_provider_ids": ["b"],
            "llm_call_timeout_seconds": 1,
        },
    )
    assert await processor._call_llm_with_retry("a", "b") == "ok"
    primary.text_chat.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await processor._call_llm_with_retry("a", "b")
    assert backup.text_chat.await_count == 1
    assert processor.usage_metrics.snapshot()["calls"] == 1


async def test_no_extra_provider_lookup_after_success_or_with_invalid_fallback():
    provider = SimpleNamespace(
        provider_config={"id": "a"},
        text_chat=AsyncMock(return_value=SimpleNamespace(completion_text="ok")),
    )
    context = SimpleNamespace(get_provider_by_id=Mock())
    processor = MemoryProcessor(
        context, provider, config={"llm_fallback_provider_ids": ["b"]}
    )
    await processor._call_llm_with_retry("a", "b")
    processor = MemoryProcessor(
        context, provider, config={"llm_fallback_provider_ids": ["b", "b"]}
    )
    provider.text_chat.side_effect = RuntimeError
    with pytest.raises(RuntimeError):
        await processor._call_llm_with_retry("a", "b", 1)
    context.get_provider_by_id.assert_not_called()


async def test_missing_primary_resolves_only_named_backups_at_startup_and_runtime(
    tmp_path, monkeypatch
):
    class DummyProvider:
        def __init__(self):
            self.provider_config = {"id": "backup"}
            self.text_chat = AsyncMock(return_value=SimpleNamespace(completion_text="ok"))

    monkeypatch.setattr(
        "astrbot_plugin_anamnesis.core.plugin_initializer.Provider", DummyProvider
    )
    backup = DummyProvider()
    providers = {"backup": backup}
    context = SimpleNamespace(
        get_provider_by_id=Mock(side_effect=providers.get),
        get_all_embedding_providers=Mock(return_value=[]),
        get_using_provider=Mock(),
        provider_manager=SimpleNamespace(inst_map=providers),
    )
    settings = {
        "llm_provider_id": "offline",
        "llm_fallback_provider_ids": ["missing", "backup"],
    }
    initializer = PluginInitializer(
        context, ConfigManager({"provider_settings": settings}), str(tmp_path)
    )
    initializer._initialize_providers(silent=True)
    assert initializer.llm_provider is backup
    processor = MemoryProcessor(context, "offline", config=settings)
    assert await processor._call_llm_with_retry("a", "b") == "ok"
    assert processor.usage_metrics.snapshot()["fallback_calls"] == 1
    context.get_using_provider.assert_not_called()
