"""Read-service persistence and final memory snapshot checks."""

import asyncio
import hashlib
import json
import os
import sys
import threading
import time
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from astrbot_plugin_anamnesis.core.plugin_read_service import PluginReadService
from astrbot_plugin_anamnesis.core.retrieval.hybrid_retriever import HybridResult


def make_plugin(tmp_path, *, enabled=True, scope_mode="legacy"):
    def get(key, default=None):
        return {
            "plugin_service.enabled": enabled,
            "filtering_settings.memory_scope_mode": scope_mode,
        }.get(key, default)

    return SimpleNamespace(
        _data_dir=tmp_path,
        _terminating=False,
        config_manager=SimpleNamespace(get=get),
        initializer=SimpleNamespace(is_initialized=True),
        context=SimpleNamespace(),
    )


@pytest.mark.asyncio
async def test_failed_grant_persistence_does_not_publish_in_memory(tmp_path):
    plugin = make_plugin(tmp_path)
    service = PluginReadService(plugin)
    service.registered = True
    service._save = AsyncMock(side_effect=OSError("disk full"))

    with pytest.raises(OSError, match="disk full"):
        await service.issue("test:group:g1", "persona-1")

    assert service._grants == {}
    assert not service.path.exists()


@pytest.mark.asyncio
async def test_grant_issue_reload_list_and_revoke_persist_only_token_hash(tmp_path):
    plugin = make_plugin(tmp_path)
    service = PluginReadService(plugin)
    service.registered = True

    issued = await service.issue("test:group:g1", "persona-1", label="research")
    identifier, secret = issued["grant"].split(".", 1)
    persisted_text = service.path.read_text(encoding="utf-8")
    persisted = json.loads(persisted_text)
    assert identifier in persisted
    assert persisted[identifier]["token_hash"] == hashlib.sha256(secret.encode()).hexdigest()
    assert secret not in persisted_text
    assert "token_hash" not in issued

    reloaded = PluginReadService(plugin)
    listed = await reloaded.list_grants()
    assert listed == [{k: v for k, v in issued.items() if k != "grant"}]
    assert "token_hash" not in listed[0]
    authorized = await reloaded._authorize(issued["grant"])
    assert authorized["origin"] == "test:group:g1"

    await reloaded.revoke(identifier)
    with pytest.raises(PermissionError):
        await reloaded._authorize(issued["grant"])
    assert json.loads(service.path.read_text(encoding="utf-8")) == {}


@pytest.mark.asyncio
async def test_expiry_prunes_grant_and_its_rate_window(tmp_path, monkeypatch):
    plugin = make_plugin(tmp_path)
    service = PluginReadService(plugin)
    service.registered = True
    now = [1_000.0]
    monkeypatch.setattr("astrbot_plugin_anamnesis.core.plugin_read_service.time.time", lambda: now[0])

    issued = await service.issue("test:group:g1", "persona-1", lifetime_days=1)
    identifier = issued["grant"].split(".", 1)[0]
    service._rate[identifier] = (0.0, 3)
    now[0] += 86_401

    assert await service.list_grants() == []
    assert service._rate == {}
    assert json.loads(service.path.read_text(encoding="utf-8")) == {}
    with pytest.raises(PermissionError):
        await service._authorize(issued["grant"])


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", [
    "not-json",
    "[]",
    '{"bad-id": {}}',
    '{"000000000000000000000000": {"id":"000000000000000000000000"}}',
])
async def test_invalid_grant_store_fails_closed(tmp_path, raw):
    plugin = make_plugin(tmp_path)
    service = PluginReadService(plugin)
    service.path.parent.mkdir(parents=True, exist_ok=True)
    service.path.write_text(raw, encoding="utf-8")

    with pytest.raises((ValueError, json.JSONDecodeError)):
        await service.list_grants()
    assert service._grants is None


def test_event_requires_the_exact_active_origin_or_explicit_background_grant(
    tmp_path, monkeypatch
):
    plugin = make_plugin(tmp_path)
    service = PluginReadService(plugin)
    active_event = SimpleNamespace(
        _execution_active=True, unified_msg_origin="test:group:g1"
    )
    event_module = types.ModuleType("astrbot.core.platform.astr_message_event")
    event_module.current_message_event = SimpleNamespace(get=lambda: active_event)
    monkeypatch.setitem(sys.modules, event_module.__name__, event_module)

    grant = {"origin": "test:group:g1", "background": False}
    assert service._event(grant, "test:group:g1") is active_event
    with pytest.raises(PermissionError):
        service._event(grant, "test:group:g2")
    with pytest.raises(PermissionError):
        service._event({**grant, "origin": "test:group:g2"}, "test:group:g2")

    event_module.current_message_event = SimpleNamespace(get=lambda: None)
    with pytest.raises(PermissionError, match="后台调用"):
        service._event(grant, "test:group:g1")
    user_plugin = make_plugin(tmp_path, scope_mode="user")
    user_service = PluginReadService(user_plugin)
    with pytest.raises(PermissionError, match="按用户共享"):
        user_service._event({**grant, "background": True}, "test:group:g1")


@pytest.mark.asyncio
async def test_access_requires_current_enabled_session_and_matching_persona(tmp_path, monkeypatch):
    from astrbot_plugin_anamnesis.core import plugin_read_service as module

    plugin = make_plugin(tmp_path)
    service = PluginReadService(plugin)
    event = SimpleNamespace(unified_msg_origin="test:group:g1")
    grant = {"origin": event.unified_msg_origin, "persona_id": "persona-1"}
    monkeypatch.setattr(module, "is_event_memory_allowed", lambda *_: True)
    monkeypatch.setattr(module, "is_session_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(module, "is_plugin_enabled_for_session", AsyncMock(return_value=True))
    monkeypatch.setattr(module, "get_persona_id", AsyncMock(return_value="persona-1"))
    monkeypatch.setattr(module, "resolve_memory_scope", lambda *_: "scope-1")

    assert await service._access(event, grant) == ("scope-1", "persona-1")
    module.get_persona_id.return_value = "persona-2"
    with pytest.raises(PermissionError, match="人格"):
        await service._access(event, grant)
    module.is_session_enabled.return_value = False
    with pytest.raises(PermissionError, match="停用"):
        await service._access(event, grant)


@pytest.mark.parametrize(("metadata", "expected"), [
    ({"status": "active", "visibility": "public", "session_id": "scope",
      "persona_id": "p1", "source_session_id": "test:group:g1"}, True),
    ({"status": "active", "visibility": "public", "session_id": "scope",
      "persona_id": "p2", "source_session_id": "test:group:g1"}, False),
    ({"status": "active", "visibility": "public", "session_id": "other-scope",
      "persona_id": "p1", "source_session_id": "test:group:g1"}, False),
    ({"status": "active", "visibility": "public", "session_id": "scope",
      "persona_id": "p1", "source_session_id": "test:group:g2"}, False),
    ({"status": "active", "visibility": "private", "session_id": "scope",
      "persona_id": "p1", "source_session_id": "test:group:g1"}, False),
    ({"status": "active", "visibility": "public", "session_id": "scope",
      "persona_id": "p1", "source_session_id": "test:group:g1", "source_windows": [1]}, False),
    ({"status": "active", "visibility": "public", "session_id": "scope",
      "persona_id": "p1", "source_session_id": "test:group:g1", "consolidated_from": [1]}, False),
])
def test_visible_memory_requires_matching_scope_persona_and_source(metadata, expected):
    assert PluginReadService._visible(
        metadata, "test:group:g1", "scope", "p1"
    ) is expected


@pytest.mark.asyncio
async def test_read_service_enforces_per_minute_limit(tmp_path):
    plugin = make_plugin(tmp_path)
    service = PluginReadService(plugin)
    service.registered = True
    identifier, secret = "0" * 24, "secret"
    service._grants = {
        identifier: {
            "id": identifier,
            "label": "",
            "origin": "test:group:g1",
            "persona_id": "persona-1",
            "background": False,
            "created_at": time.time(),
            "expires_at": time.time() + 86_400,
            "token_hash": hashlib.sha256(secret.encode()).hexdigest(),
        }
    }
    service._event = lambda *_: SimpleNamespace(unified_msg_origin="test:group:g1")
    service._read_granted = AsyncMock(return_value=[])

    for _ in range(30):
        assert await service.recent(grant=f"{identifier}.{secret}", origin="test:group:g1") == []
    with pytest.raises(PermissionError, match="每分钟 30 次"):
        await service.recent(grant=f"{identifier}.{secret}", origin="test:group:g1")
    assert service._admissions == 0


@pytest.mark.asyncio
async def test_read_service_caps_concurrent_admissions(tmp_path):
    plugin = make_plugin(tmp_path)
    service = PluginReadService(plugin)
    service.registered = True
    identifier, secret = "1" * 24, "secret"
    service._grants = {
        identifier: {
            "id": identifier,
            "label": "",
            "origin": "test:group:g1",
            "persona_id": "persona-1",
            "background": False,
            "created_at": time.time(),
            "expires_at": time.time() + 86_400,
            "token_hash": hashlib.sha256(secret.encode()).hexdigest(),
        }
    }
    service._event = lambda *_: SimpleNamespace(unified_msg_origin="test:group:g1")
    release = asyncio.Event()

    async def stalled(*_):
        await release.wait()
        return []

    service._read_granted = stalled
    requests = [asyncio.create_task(service.recent(
        grant=f"{identifier}.{secret}", origin="test:group:g1"
    )) for _ in range(4)]
    for _ in range(100):
        if service._admissions == 4:
            break
        await asyncio.sleep(0)
    assert service._admissions == 4
    with pytest.raises(PermissionError, match="繁忙"):
        await service.recent(grant=f"{identifier}.{secret}", origin="test:group:g1")

    release.set()
    assert await asyncio.gather(*requests) == [[], [], [], []]
    assert service._admissions == 0


@pytest.mark.asyncio
async def test_cancelled_grant_write_settles_atomic_replacement(tmp_path, monkeypatch):
    plugin = make_plugin(tmp_path)
    service = PluginReadService(plugin)
    service.registered = True
    entered_replace, release_replace = threading.Event(), threading.Event()
    original_replace = os.replace

    def blocked_replace(source, destination):
        entered_replace.set()
        if not release_replace.wait(timeout=5):
            raise TimeoutError("test did not release atomic replacement")
        return original_replace(source, destination)

    monkeypatch.setattr("astrbot_plugin_anamnesis.core.plugin_read_service.os.replace", blocked_replace)
    issue = asyncio.create_task(service.issue("test:group:g1", "persona-1"))
    assert await asyncio.to_thread(entered_replace.wait, 5)
    issue.cancel()
    release_replace.set()

    with pytest.raises(asyncio.CancelledError):
        await issue
    disk_grants = json.loads(service.path.read_text(encoding="utf-8"))
    assert service._grants == disk_grants
    assert len(disk_grants) == 1
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.asyncio
async def test_read_reloads_memory_after_final_host_access_check(tmp_path):
    origin = "test:group:g1"
    grant = {"id": "grant-1", "origin": origin, "persona_id": "persona-1"}
    event = SimpleNamespace(unified_msg_origin=origin)
    state = {"text": "original memory", "access_checks": 0}
    result = HybridResult(
        doc_id=7,
        bm25_score=0.1,
        vector_score=0.2,
        final_score=0.3,
        rrf_score=0.4,
        content=state["text"],
        metadata={
            "status": "active",
            "visibility": "public",
            "session_id": origin,
            "persona_id": "persona-1",
            "source_session_id": origin,
            "importance": 0.8,
        },
    )

    class Engine:
        def __init__(self):
            self._active_write_tasks = {}
            self._writes_closing = False

        async def filter_recall_lifecycle(self, rows):
            return [result.__class__(
                doc_id=result.doc_id,
                bm25_score=result.bm25_score,
                vector_score=result.vector_score,
                final_score=result.final_score,
                rrf_score=result.rrf_score,
                content=state["text"],
                metadata=dict(result.metadata),
            )]

        @staticmethod
        def _filter_by_retrieval_policy(rows):
            return rows

    engine = Engine()
    engine.hybrid_retriever = SimpleNamespace(search=AsyncMock(return_value=[result]))
    plugin = SimpleNamespace(
        _data_dir=tmp_path,
        _terminating=False,
        config_manager=SimpleNamespace(get=lambda key, default=None: True),
        initializer=SimpleNamespace(is_initialized=True, memory_engine=engine),
    )
    service = PluginReadService(plugin)
    service._event = lambda *_: event

    async def access(*_):
        state["access_checks"] += 1
        if state["access_checks"] == 2:
            state["text"] = "edited while checking host access"
        return (grant["origin"], grant["persona_id"])

    service._access = AsyncMock(side_effect=access)
    service._authorize = AsyncMock(return_value=grant)

    rows = await service._read_granted(
        "coffee", "grant-1.secret", grant, event, origin, 5
    )

    assert state["access_checks"] == 2
    assert rows[0]["text"] == "edited while checking host access"

\n