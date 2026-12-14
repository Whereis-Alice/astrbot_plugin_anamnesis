"""Summary jobs preserve complete reply windows, scope and history revisions."""

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from astrbot.api.platform import MessageType
from astrbot_plugin_anamnesis.core.base.config_manager import ConfigManager
from astrbot_plugin_anamnesis.core.event_handler_modules.memory_reflection import (
    MemoryReflection,
)
from astrbot_plugin_anamnesis.core.managers.conversation_manager import (
    ConversationManager,
)
from astrbot_plugin_anamnesis.core.managers.summary_runtime import SummaryRuntimeManager
from astrbot_plugin_anamnesis.storage.conversation_store import ConversationStore

SESSION = "webchat:FriendMessage:alice"


class Event:
    unified_msg_origin = SESSION

    def get_sender_id(self): return "alice"
    def get_sender_name(self): return "Alice"
    def get_platform_name(self): return "webchat"
    def get_group_id(self): return ""
    def get_message_type(self): return MessageType.FRIEND_MESSAGE


@pytest_asyncio.fixture
async def runtime(tmp_path, monkeypatch):
    store = ConversationStore(str(tmp_path / "conversation.db"))
    await store.initialize()
    conversations = ConversationManager(store)
    config = ConfigManager({"reflection_engine": {"idle_summary": {
        "enabled": True, "idle_minutes": 1, "min_messages": 2,
        "max_jobs_per_day": 2, "cooldown_minutes": 1,
    }}})
    processor = SimpleNamespace(
        process_conversation=AsyncMock(return_value=("summary", {"topics": ["tea"]}, .8)),
        classify_atoms_from_metadata=Mock(return_value=[]),
    )
    engine = SimpleNamespace(add_memory=AsyncMock(return_value=44), undo_summary_write=AsyncMock())
    context = SimpleNamespace(get_config=lambda: {"timezone": "UTC"})
    reflection = MemoryReflection(context, config, engine, processor, conversations, Mock(), set(), set(), asyncio.Lock())
    runtime = SummaryRuntimeManager(reflection, tmp_path)
    monkeypatch.setattr("astrbot_plugin_anamnesis.core.managers.summary_runtime.get_persona_id", AsyncMock(return_value="persona-A"))
    monkeypatch.setattr("astrbot_plugin_anamnesis.core.managers.summary_runtime.passive_group_capture.is_session_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr("astrbot_plugin_anamnesis.core.managers.summary_runtime.passive_group_capture.is_plugin_enabled_for_session", AsyncMock(return_value=True))
    try:
        yield runtime
    finally:
        await runtime.stop()
        await store.close()


async def pair(runtime, session_id=SESSION, timestamp=None):
    conversations = runtime.conversations
    stamp = timestamp or time.time() - 180
    await conversations.add_message(session_id, "user", "I like tea", "alice", platform="webchat", timestamp=stamp)
    reply = await conversations.add_message(session_id, "assistant", "I remember", "bot", platform="webchat", timestamp=stamp + 1)
    event = Event()
    event.unified_msg_origin = session_id
    await runtime.remember_boundary(event, reply, await conversations.store.get_message_count(session_id), 0)
    boundary = await conversations.get_session_metadata(session_id, "summary_boundary")
    boundary["completed_at"] = time.time() - 180
    await conversations.update_session_metadata(session_id, "summary_boundary", boundary)
    return reply


@pytest.mark.asyncio
async def test_idle_persists_exact_scope_and_completes_a_window(runtime):
    await pair(runtime)
    operation = await runtime.request_summary(SESSION, trigger="idle")
    result = await runtime.wait(operation["operation_id"])
    assert result["status"] == "completed"
    assert result["completed_windows"] == result["total_windows"] == 1
    kwargs = runtime.reflection.memory_engine.add_memory.await_args.kwargs
    assert kwargs["session_id"] == SESSION
    assert kwargs["persona_id"] == "persona-A"
    assert kwargs["metadata"]["source_revision"] == 0
    assert kwargs["metadata"]["source_message_ids"] == [1, 2]
    assert await runtime.conversations.get_session_metadata(SESSION, "last_summarized_index") == 2
    state = json.loads(runtime._state_path.read_text(encoding="utf-8"))
    assert state["started"] == 1
    assert state["jobs"][-1]["status"] == "completed"


@pytest.mark.asyncio
async def test_idle_never_summarizes_a_user_message_after_the_reply_boundary(runtime):
    await pair(runtime)
    await runtime.conversations.add_message(SESSION, "user", "an unfinished question", "alice")
    with pytest.raises(ValueError, match="新消息"):
        await runtime.request_summary(SESSION, trigger="idle")
    runtime.reflection.memory_engine.add_memory.assert_not_awaited()
    assert SESSION not in runtime.reflection._storage_sessions_inflight


@pytest.mark.asyncio
async def test_manual_trims_pending_user_tail_and_reports_real_progress(runtime):
    await pair(runtime)
    await runtime.conversations.add_message(SESSION, "user", "not answered yet", "alice")
    entered, release = asyncio.Event(), asyncio.Event()
    async def process(**kwargs):
        entered.set()
        await release.wait()
        assert [message.role for message in kwargs["messages"]] == ["user", "assistant"]
        return "summary", {"topics": []}, .5
    runtime.reflection.memory_processor.process_conversation.side_effect = process
    operation = await runtime.request_summary(SESSION, event=Event())
    await entered.wait()
    status = runtime.summary_status(operation["operation_id"])
    assert status["stage"] == "summarizing" and status["completed_windows"] == 0
    assert status["end_index"] == 2
    duplicate = await runtime.request_summary(SESSION, event=Event())
    assert duplicate["operation_id"] == operation["operation_id"]
    release.set()
    assert (await runtime.wait(operation["operation_id"]))["status"] == "completed"
    assert await runtime.conversations.get_session_metadata(SESSION, "last_summarized_index") == 2


@pytest.mark.asyncio
async def test_history_revision_changed_while_model_runs_prevents_write(runtime):
    await pair(runtime)
    async def process(**kwargs):
        await runtime.conversations.clear_session(SESSION)
        return "stale", {"topics": []}, .5
    runtime.reflection.memory_processor.process_conversation.side_effect = process
    operation = await runtime.request_summary(SESSION, event=Event())
    result = await runtime.wait(operation["operation_id"])
    assert result["status"] == "failed"
    runtime.reflection.memory_engine.add_memory.assert_not_awaited()
    assert await runtime.conversations.get_session_metadata(SESSION, "last_summarized_index", 0) == 0


@pytest.mark.asyncio
async def test_history_revision_changed_during_write_compensates_memory(runtime):
    await pair(runtime)
    async def write(**kwargs):
        await runtime.conversations.clear_session(SESSION)
        return 44
    runtime.reflection.memory_engine.add_memory.side_effect = write
    operation = await runtime.request_summary(SESSION, event=Event())
    assert (await runtime.wait(operation["operation_id"]))["status"] == "failed"
    runtime.reflection.memory_engine.undo_summary_write.assert_awaited_once_with(44, None)


@pytest.mark.asyncio
async def test_restart_retains_budget_and_marks_unfinished_jobs_interrupted(runtime):
    await pair(runtime)
    operation = await runtime.request_summary(SESSION, trigger="idle")
    await runtime.wait(operation["operation_id"])
    state = json.loads(runtime._state_path.read_text(encoding="utf-8"))
    state["jobs"][-1].update(status="running", stage="storing")
    runtime._state_path.write_text(json.dumps(state), encoding="utf-8")
    replacement = SummaryRuntimeManager(runtime.reflection, runtime._state_path.parent)
    try:
        await replacement.start()
        assert replacement._budget["started"] == 1
        assert replacement.summary_status(operation["operation_id"])["status"] == "interrupted"
    finally:
        await replacement.stop()


@pytest.mark.asyncio
async def test_idle_rechecks_current_permissions_and_routing(runtime, monkeypatch):
    await pair(runtime)
    monkeypatch.setattr("astrbot_plugin_anamnesis.core.managers.summary_runtime.passive_group_capture.is_plugin_enabled_for_session", AsyncMock(return_value=False))
    with pytest.raises(ValueError, match="停用"):
        await runtime.request_summary(SESSION, trigger="idle")
    runtime.reflection.memory_engine.add_memory.assert_not_awaited()


@pytest.mark.asyncio
async def test_idle_rejects_saved_boundary_after_persona_changes(runtime, monkeypatch):
    await pair(runtime)
    monkeypatch.setattr(
        "astrbot_plugin_anamnesis.core.managers.summary_runtime.get_persona_id",
        AsyncMock(return_value="persona-B"),
    )

    with pytest.raises(ValueError, match="人格已变化"):
        await runtime.request_summary(SESSION, trigger="idle")

    runtime.reflection.memory_engine.add_memory.assert_not_awaited()
    assert SESSION not in runtime.reflection._storage_sessions_inflight


@pytest.mark.asyncio
async def test_cancellation_while_waiting_for_provider_marks_job_interrupted(runtime):
    await pair(runtime)
    await runtime._provider_semaphore.acquire()
    try:
        operation = await runtime.request_summary(SESSION, trigger="idle")
        task = runtime._tasks[operation["operation_id"]]
        await asyncio.sleep(0)  # Let _run_job block acquiring the provider slot.
        assert not task.done()

        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

        result = runtime.summary_status(operation["operation_id"])
        assert result["status"] == "interrupted"
        assert result["stage"] == "interrupted"
        assert SESSION not in runtime.reflection._storage_sessions_inflight
        persisted = json.loads(runtime._state_path.read_text(encoding="utf-8"))
        assert persisted["jobs"][-1]["status"] == "interrupted"
    finally:
        runtime._provider_semaphore.release()


@pytest.mark.asyncio
async def test_scan_cursor_moves_past_busy_first_session_without_skipping_candidates(runtime):
    await pair(runtime)
    second = "webchat:FriendMessage:bob"
    await pair(runtime, second)
    first = await runtime.scan_idle_once()
    assert len(first) == 1 and first[0]["session_id"] == SESSION
    await runtime.wait(first[0]["operation_id"])
    await asyncio.sleep(0)
    second_jobs = await runtime.scan_idle_once()
    assert len(second_jobs) == 1 and second_jobs[0]["session_id"] == second
    await runtime.wait(second_jobs[0]["operation_id"])
    assert runtime._budget["started"] == 2


@pytest.mark.asyncio
async def test_stop_has_a_deadline_when_a_provider_suppresses_cancellation(runtime):
    await pair(runtime)
    entered, release = asyncio.Event(), asyncio.Event()
    async def process(**kwargs):
        entered.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            await release.wait()
        return "late summary", {"topics": []}, .5
    runtime.reflection.memory_processor.process_conversation.side_effect = process
    runtime.SHUTDOWN_TIMEOUT_SECONDS = .02
    operation = await runtime.request_summary(SESSION, event=Event())
    await entered.wait()
    started = time.monotonic()
    await runtime.stop()
    assert time.monotonic() - started < .5
    assert runtime.summary_status(operation["operation_id"])["status"] == "interrupted"
    release.set()
    await asyncio.gather(*list(runtime._tasks.values()), return_exceptions=True)
    runtime.reflection.memory_engine.add_memory.assert_not_awaited()
    assert SESSION not in runtime.reflection._storage_sessions_inflight


@pytest.mark.asyncio
async def test_stop_during_memory_write_finishes_cursor_commit(runtime):
    await pair(runtime)
    entered, release = asyncio.Event(), asyncio.Event()
    async def write(**kwargs):
        entered.set()
        await release.wait()
        return 44
    runtime.reflection.memory_engine.add_memory.side_effect = write
    runtime.SHUTDOWN_TIMEOUT_SECONDS = .02
    operation = await runtime.request_summary(SESSION, event=Event())
    await entered.wait()
    await runtime.stop()
    assert runtime.summary_status(operation["operation_id"])["status"] == "interrupted"
    release.set()
    await asyncio.gather(*list(runtime._tasks.values()), return_exceptions=True)
    assert await runtime.conversations.get_session_metadata(SESSION, "last_summarized_index") == 2
    runtime.reflection.memory_engine.undo_summary_write.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_resummary_never_moves_a_later_cursor_backwards(runtime):
    await pair(runtime)
    await pair(runtime)
    await runtime.conversations.update_session_metadata(SESSION, "last_summarized_index", 4)
    operation = await runtime.request_summary(SESSION, 2, event=Event())
    result = await runtime.wait(operation["operation_id"])
    assert result["status"] == "completed"
    assert result["start_index"] == 2
    assert await runtime.conversations.get_session_metadata(SESSION, "last_summarized_index") == 4
