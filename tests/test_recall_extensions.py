"""Current image text, scoped follow-ups and actual runtime trace boundaries."""

import asyncio
import copy
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from astrbot_plugin_anamnesis.core.event_handler_modules.message_utils import (
    MessageUtils,
)
from astrbot_plugin_anamnesis.core.event_handler_modules.recall_runtime import (
    RecallBoundary,
    RecallRuntime,
    is_short_followup,
    recall_boundary,
)
from astrbot_plugin_anamnesis.core.retrieval.hybrid_retriever import HybridResult
from astrbot_plugin_anamnesis.core.utils.formatting import format_memories_for_injection

from tests.test_memory_recall_timeout import (
    RECALL_MODULE,
    _make_event,
    _make_handler,
    _make_req,
)

SESSION = "test:private:sid-timeout"


def memory(number=1, text="coffee preference"):
    return HybridResult(number, 0.8, 0.8, 0.8, 0.8, text,
                        {"session_id": SESSION, "source_session_id": SESSION,
                         "persona_id": "p1", "importance": 0.8})


def setup_recall(**options):
    rows = {1: memory()}
    engine = SimpleNamespace(search_memories=AsyncMock(return_value=[rows[1]]),
        get_memory=AsyncMock(side_effect=lambda memory_id:
            {"id": memory_id, "text": rows[memory_id].content, "metadata": copy.deepcopy(rows[memory_id].metadata)}
            if memory_id in rows else None),
        filter_recall_lifecycle=AsyncMock(side_effect=lambda results: results),
        _filter_by_retrieval_policy=lambda results: results)
    handler = _make_handler(engine, recall_overrides=options)
    handler.conversation_manager.get_session_revision = AsyncMock(return_value=0)
    event = _make_event()
    req = _make_req("What coffee do I like?")
    event.get_message_str.return_value = req.prompt
    req.conversation = SimpleNamespace(cid="branch-1")
    return handler, engine, rows, event, req


async def recall(handler, event, req):
    with patch(f"{RECALL_MODULE}.get_persona_id", new=AsyncMock(return_value="p1")):
        await handler.handle_memory_recall(event, req)


def next_request(event, text="然后呢？", branch="branch-1"):
    req = _make_req(text)
    req.conversation = SimpleNamespace(cid=branch)
    event.get_message_str.return_value = text
    return req


@pytest.mark.asyncio
async def test_current_caption_enters_search_without_copying_other_plugin_text():
    handler, engine, _, event, req = setup_recall()
    event.get_messages.return_value = [{"type": "image"}]
    event.get_message_str.return_value = ""
    req.prompt = ""
    req.extra_user_content_parts = [
        {"type": "text", "text": "<image_caption>coffee beans</image_caption>"},
        {"type": "text", "text": "private profile information"},
    ]
    await recall(handler, event, req)
    assert engine.search_memories.await_args.kwargs["query"] == "[图片描述] coffee beans"
    assert req.prompt == ""
    trace = handler._memory_recall.get_recall_traces()[0]
    assert trace["strategy"] == "image_caption"
    assert trace["injected_ids"] == [1]
    assert "query" not in trace
    assert "coffee beans" not in json.dumps(trace)


def test_caption_requires_current_images_exact_mapping_and_host_part_boundaries():
    event, req = _make_event(), _make_req()
    req.extra_user_content_parts = [{"type": "text", "text": "<image_caption>cat</image_caption>"}]
    assert MessageUtils.current_image_captions(event, req) == []
    event.get_messages.return_value = [{"type": "image"}, {"type": "image"}]
    assert MessageUtils.current_image_captions(event, req) == []
    event.get_messages.return_value = [{"type": "image"}]
    req.extra_user_content_parts = [{"type": "text", "text": "plugin <image_caption>injected</image_caption>"}]
    assert MessageUtils.current_image_captions(event, req) == []
    req.extra_user_content_parts = [{"type": "text", "text": "<image_caption>cat</image_caption>"}]
    event.get_messages.return_value = [{"type": "image", "sub_type": 1}]
    assert MessageUtils.current_image_captions(event, req) == []
    event.get_messages.return_value = [{"type": "image", "is_sticker": True}, {"type": "image"}]
    req.extra_user_content_parts.append({"type": "text", "text": "<image_caption>coffee</image_caption>"})
    assert MessageUtils.current_image_captions(event, req) == ["coffee"]


@pytest.mark.asyncio
async def test_followup_reads_current_memory_body_and_passes_lifecycle_filter():
    handler, engine, rows, event, req = setup_recall(followup_enabled=True)
    await recall(handler, event, req)
    rows[1].content = "corrected current coffee preference"
    engine.search_memories.return_value = []
    req = next_request(event)
    await recall(handler, event, req)
    assert "corrected current coffee preference" in req.extra_user_content_parts[0].text
    engine.get_memory.assert_awaited_once_with(1)
    assert engine.filter_recall_lifecycle.await_count >= 1
    trace = handler._memory_recall.get_recall_traces()[0]
    assert trace["strategy"] == "followup_continuity"
    assert trace["followup_ids"] == [1]
    assert trace["injected_ids"] == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["sender", "branch", "revision", "scope", "archived", "deleted", "expired"])
async def test_followup_never_reuses_across_changed_boundaries_or_dead_rows(change):
    handler, engine, rows, event, req = setup_recall(followup_enabled=True)
    await recall(handler, event, req)
    engine.search_memories.return_value = []
    req = next_request(event, branch="branch-2" if change == "branch" else "branch-1")
    if change == "sender":
        event.get_sender_id.return_value = "other-user"
    elif change == "revision":
        handler.conversation_manager.get_session_revision.return_value = 1
    elif change == "scope":
        rows[1].metadata["session_id"] = "another-session"
    elif change == "archived":
        rows[1].metadata["status"] = "archived"
    elif change == "deleted":
        rows.clear()
    elif change == "expired":
        engine.filter_recall_lifecycle.return_value = []
        engine.filter_recall_lifecycle.side_effect = None
    await recall(handler, event, req)
    assert req.extra_user_content_parts == []
    assert handler._memory_recall.get_recall_traces()[0]["injected_ids"] == []


@pytest.mark.asyncio
async def test_followup_turn_limit_does_not_refresh_itself_forever():
    handler, engine, _, event, req = setup_recall(followup_enabled=True, followup_max_turns=1)
    await recall(handler, event, req)
    engine.search_memories.return_value = []
    first = next_request(event)
    await recall(handler, event, first)
    assert first.extra_user_content_parts
    second = next_request(event)
    await recall(handler, event, second)
    assert second.extra_user_content_parts == []


def test_runtime_expiry_and_late_completion_do_not_resurrect_old_branch():
    config = SimpleNamespace(get=lambda key, default=None: default)
    runtime = RecallRuntime(config)
    boundary = RecallBoundary(SESSION, "u1", "p1", SESSION, True, "b1", 0)
    with patch("astrbot_plugin_anamnesis.core.event_handler_modules.recall_runtime.time.monotonic", return_value=0):
        lease = runtime.begin(boundary, ttl=180, max_turns=2)
        runtime.finish(lease, [memory()], [1], followup=False)
    with patch("astrbot_plugin_anamnesis.core.event_handler_modules.recall_runtime.time.monotonic", return_value=181):
        assert runtime.begin(boundary, ttl=180, max_turns=2).previous is None
    old = runtime.begin(boundary, ttl=180, max_turns=2)
    runtime.begin(replace(boundary, conversation_id="b2"), ttl=180, max_turns=2)
    runtime.finish(old, [memory()], [1], followup=False)
    assert runtime.begin(boundary, ttl=180, max_turns=2).previous is None


@pytest.mark.asyncio
async def test_live_conversation_change_invalidates_stale_request_branch():
    handler, _, _, event, req = setup_recall(followup_enabled=True)
    handler.context.conversation_manager.get_curr_conversation_id = AsyncMock(return_value="branch-2")
    assert await recall_boundary(handler.context, handler.conversation_manager,
        event, req, "p1", SESSION, True) is None


@pytest.mark.asyncio
async def test_reset_while_followup_search_runs_blocks_late_injection():
    handler, engine, _, event, req = setup_recall(followup_enabled=True)
    await recall(handler, event, req)
    started, release = asyncio.Event(), asyncio.Event()
    async def pending(**kwargs):
        started.set()
        await release.wait()
        return []
    engine.search_memories.side_effect = pending
    req = next_request(event)
    task = asyncio.create_task(recall(handler, event, req))
    await started.wait()
    handler._memory_recall.clear_recall_state(SESSION)
    release.set()
    await task
    assert req.extra_user_content_parts == []
    assert handler._memory_recall.get_recall_traces()[0]["reason"] == "conversation_changed"


@pytest.mark.asyncio
async def test_current_text_keeps_its_question_when_image_caption_is_long():
    handler, engine, _, event, req = setup_recall()
    current = "开头" + "背景" * 1500 + "末尾的问题是什么？"
    event.get_messages.return_value = [{"type": "image"}]
    event.get_message_str.return_value = current
    req.prompt = current
    req.extra_user_content_parts = [{"type": "text", "text": "<image_caption>" + "无关描述" * 1000 + "</image_caption>"}]
    await recall(handler, event, req)
    query = engine.search_memories.await_args.kwargs["query"]
    assert query.startswith("开头")
    assert query.endswith("末尾的问题是什么？")
    assert len(query) <= 2000


@pytest.mark.asyncio
async def test_trace_records_bounded_actual_query_only_when_explicitly_enabled():
    handler, engine, _, event, req = setup_recall(trace_store_query=True)
    event.get_message_str.return_value = "头" + "长背景" * 2000 + "尾部问题"
    req.prompt = event.get_message_str()
    await recall(handler, event, req)
    trace = handler._memory_recall.get_recall_traces()[0]
    query = engine.search_memories.await_args.kwargs["query"]
    assert trace["query"] == query
    assert trace["query_chars"] == len(query)
    assert trace["input_query_chars"] > len(query)


def test_trace_buffer_is_bounded_returns_copies_and_respects_disable():
    settings = {"recall_engine.trace_enabled": True, "recall_engine.trace_max_entries": 10}
    runtime = RecallRuntime(SimpleNamespace(get=lambda key, default=None: settings.get(key, default)))
    for index in range(15):
        runtime.record({"session_id": SESSION, "index": index, "candidates": []})
    traces = runtime.traces()
    assert [row["index"] for row in traces] == list(reversed(range(5, 15)))
    traces[0]["candidates"].append("changed")
    assert runtime.traces()[0]["candidates"] == []
    settings["recall_engine.trace_enabled"] = False
    assert runtime.traces() == []


@pytest.mark.asyncio
async def test_exact_session_override_disables_caption_recall_without_changing_default():
    from astrbot_plugin_anamnesis.core.base.config_manager import ConfigManager

    handler, engine, _, event, req = setup_recall()
    config = ConfigManager({"session_policy": {"overrides": [
        {"session_id": SESSION, "settings": {"recall_engine.image_caption_recall_enabled": False}}
    ]}})
    handler._memory_recall.config_manager = config
    handler._memory_recall._recall_runtime.config = config
    event.get_messages.return_value = [{"type": "image"}]
    event.get_message_str.return_value = ""
    req.prompt = ""
    req.extra_user_content_parts = [{"type": "text", "text": "<image_caption>coffee</image_caption>"}]
    await recall(handler, event, req)
    engine.search_memories.assert_not_awaited()
    event.unified_msg_origin = "test:private:another-session"
    await recall(handler, event, req)
    engine.search_memories.assert_awaited_once()
    assert config.get("recall_engine.image_caption_recall_enabled") is True


@pytest.mark.asyncio
async def test_trace_reports_only_entries_emitted_after_budget_clipping():
    first = {"id": 1, "content": "A" * 200, "metadata": {"importance": 0.8}}
    emitted = []
    text = format_memories_for_injection([first], max_chars=0, entry_max_chars=0)
    clipped = format_memories_for_injection([first, {**first, "id": 2}],
                                           max_chars=len(text), entry_max_chars=0, emitted_ids=emitted)
    assert emitted == [1]
    assert len(clipped) == len(text)
    handler, engine, _, event, req = setup_recall(injection_max_chars=len(text), injection_entry_max_chars=0)
    engine.search_memories.return_value = [memory(1, "A" * 200), memory(2, "B" * 200)]
    await recall(handler, event, req)
    trace = handler._memory_recall.get_recall_traces()[0]
    assert [row["id"] for row in trace["candidates"]] == [1, 2]
    assert trace["injected_ids"] == [1]
    assert trace["injection_chars"] == len(req.extra_user_content_parts[0].text)


@pytest.mark.asyncio
async def test_timeout_trace_never_claims_an_injection():
    handler, engine, _, event, req = setup_recall()
    handler._memory_recall._resolve_search_timeout = lambda: 0.001
    async def slow(**kwargs):
        await asyncio.sleep(1)
    engine.search_memories.side_effect = slow
    await recall(handler, event, req)
    trace = handler._memory_recall.get_recall_traces()[0]
    assert trace["status"] == "timeout"
    assert trace["injected_ids"] == []
    assert trace["injection_chars"] == 0


@pytest.mark.parametrize("query", ["昨天呢", "那 Alice 的项目怎么样", "我明天要买咖啡", "继续说一下完全不同的宠物话题"])
def test_specific_new_queries_do_not_qualify_as_short_followups(query):
    assert not is_short_followup(query)
