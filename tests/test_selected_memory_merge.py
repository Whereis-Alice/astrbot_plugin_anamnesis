"""Real SQLite coverage for source-bound manual merges and whole-operation rollback."""

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from astrbot_plugin_anamnesis.core.base.config_manager import ConfigManager
from astrbot_plugin_anamnesis.core.managers.memory_administration import (
    MemoryAdministration,
)
from astrbot_plugin_anamnesis.core.models.memory_atom import AtomType, MemoryAtom

from tests.test_memory_transfer_runtime_safety import _engine


@pytest_asyncio.fixture
async def service(tmp_path):
    engine = await _engine(tmp_path / "merge.db")
    engine.atom_enabled = False
    processor = SimpleNamespace(merge_memories=AsyncMock(return_value={
        "summary": "喜欢咖啡和读书", "key_facts": ["喜欢咖啡", "喜欢读书"],
        "topics": ["爱好"], "importance": .6,
    }))
    administration = MemoryAdministration(engine, ConfigManager({}), processor)
    engine.memory_administration = administration
    await administration.initialize()
    try:
        yield administration
    finally:
        await engine.close()


async def add(service, text="喜欢咖啡", *, scope="qq:GroupMessage:1", persona="p", source=None, atoms=None):
    return await service.engine.add_memory(content=text, session_id=scope, persona_id=persona,
        metadata={"status": "active", "source_session_id": source or scope, "key_facts": [text],
                  "source_group": "qq:GroupMessage:1", "source_group_name": "读书群"},
        source_messages=[{"role": "user", "content": text, "sender_id": "u", "session_id": source or scope}],
        atoms=atoms, preserve_atom_lifecycle=atoms is not None)


async def prepare(service):
    ids = [await add(service), await add(service, "喜欢读书")]
    preview = await service.preview_selected_merge(ids, actor="webui:a")
    return ids, preview


async def finish(service, operation_id):
    if task := service._jobs.get(operation_id):
        await task
    return await service.store.get(operation_id)


async def execute(service, preview):
    await service.execute_selected_merge(preview["operation_id"], preview["confirmation_token"], actor="webui:a")
    return await finish(service, preview["operation_id"])


@pytest.mark.asyncio
async def test_preview_is_read_only_and_merge_and_rollback_keep_sources_and_profile_dependencies(service):
    ids, preview = await prepare(service)
    originals = [await service.snapshot(memory_id) for memory_id in ids]
    assert [await service.snapshot(memory_id) for memory_id in ids] == originals
    assert preview["status"] == "preview" and preview["new_content"] == "喜欢咖啡和读书"
    profiles = SimpleNamespace(set_source_suppressed=AsyncMock())
    service.engine.user_profile_manager = profiles
    operation = await execute(service, preview)
    assert operation["status"] == "completed"
    new_id = operation["result"]["new_memory_id"]
    merged = await service.snapshot(new_id)
    assert merged["metadata"]["source_group_name"] == "读书群"
    assert merged["metadata"]["consolidated_from"] == ids
    assert merged["source_messages"] == originals[0]["source_messages"] + originals[1]["source_messages"]
    for memory_id in ids:
        assert (await service.snapshot(memory_id))["metadata"]["status"] == "archived"
    profiles.set_source_suppressed.assert_awaited_with(ids, True)
    assert (await service.selected_merge_status(operation["id"], actor="webui:a"))["can_rollback"]
    await service.rollback_selected_merge(operation["id"], actor="webui:a")
    rolled_back = await finish(service, operation["id"])
    assert rolled_back["status"] == "rolled_back"
    assert (await service.snapshot(new_id))["metadata"]["status"] == "archived"
    for memory_id, original in zip(ids, originals):
        restored = await service.snapshot(memory_id)
        assert restored["text"] == original["text"]
        assert restored["source_messages"] == original["source_messages"]
        assert restored["metadata"]["status"] == "active"
        assert any(call.args == ([memory_id], False) for call in profiles.set_source_suppressed.await_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize("values", [[1], [1, 1], [True, 2], [1, "2"], list(range(1, 22)), [1, 2**64]])
async def test_selection_requires_two_to_twenty_distinct_sqlite_ids(service, values):
    with pytest.raises(ValueError):
        await service.preview_selected_merge(values)
    service.processor.merge_memories.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [{"scope": "qq:GroupMessage:2"}, {"persona": "other"}, {"source": "qq:GroupMessage:2"}])
async def test_cross_scope_persona_or_real_source_is_rejected_before_llm(service, change):
    first, second = await add(service), await add(service, "喜欢读书", **change)
    with pytest.raises(ValueError, match="作用域|来源"):
        await service.preview_selected_merge([first, second])
    service.processor.merge_memories.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("result", [
    {"summary": "truncated", "truncated_ids": [1]},
    {"summary": "skipped", "skipped_ids": [1]},
    {"summary": "not all", "merged_ids": [1]},
    {"summary": "", "key_facts": []},
])
async def test_incomplete_generation_never_creates_a_plan_or_changes_sources(service, result):
    ids = [await add(service), await add(service, "喜欢读书")]
    service.processor.merge_memories.return_value = result
    with pytest.raises(ValueError):
        await service.preview_selected_merge(ids)
    assert await service.store.list() == []
    for memory_id in ids:
        assert (await service.snapshot(memory_id))["metadata"]["status"] == "active"


@pytest.mark.asyncio
async def test_token_is_actor_bound_expiring_and_single_use(service):
    _, preview = await prepare(service)
    with pytest.raises(ValueError, match="凭据"):
        await service.execute_selected_merge(preview["operation_id"], preview["confirmation_token"], actor="webui:b")
    with pytest.raises(ValueError, match="凭据"):
        await service.execute_selected_merge(preview["operation_id"], "yes", actor="webui:a")
    async with service.store.connection(write=True) as db:
        await db.execute("UPDATE memory_admin_operations SET token_expires=0 WHERE id=?", (preview["operation_id"],))
    with pytest.raises(ValueError, match="凭据"):
        await execute(service, preview)
    _, second = await prepare(service)
    operation = await execute(service, second)
    assert operation["status"] == "completed"
    with pytest.raises(ValueError):
        await execute(service, second)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["source", "metadata", "uuid"])
async def test_preview_cannot_authorize_later_changed_or_reused_source(service, change):
    ids, preview = await prepare(service)
    if change == "source":
        await service.engine.save_memory_source(ids[0], [{"content": "changed"}])
    elif change == "metadata":
        await service.engine.update_memory(ids[0], {"metadata": {"notes": "changed"}})
    else:
        await service.engine.db_connection.execute("UPDATE documents SET doc_id='replacement' WHERE id=?", (ids[0],))
        await service.engine.db_connection.commit()
    with pytest.raises(ValueError, match="变化"):
        await execute(service, preview)
    for memory_id in ids:
        assert (await service.snapshot(memory_id))["metadata"]["status"] == "active"


@pytest.mark.asyncio
async def test_only_live_facts_reach_llm_and_merge_does_not_renew_absolute_ttl(service):
    service.engine.atom_enabled = True
    expiry = time.time() + 3600
    live = MemoryAtom(parent_memory_id=0, atom_type=AtomType.PREFERENCE, content="喜欢咖啡", expires_at=expiry)
    expired = MemoryAtom(parent_memory_id=0, atom_type=AtomType.PREFERENCE, content="已经过期", expires_at=time.time()-10)
    first = await add(service, "喜欢咖啡和已经过期", atoms=[live, expired])
    second = await add(service, "喜欢读书")
    preview = await service.preview_selected_merge([first, second], actor="webui:a")
    model_input = service.processor.merge_memories.await_args.args[0]
    assert "已经过期" not in json.dumps(model_input, ensure_ascii=False)
    original_atoms = await service.engine.snapshot_archived_atom_lifecycle(first)
    operation = await execute(service, preview)
    assert operation["status"] == "completed"
    new_id = operation["result"]["new_memory_id"]
    output_atoms = await service.engine.atom_store.get_by_parent(new_id)
    assert next(atom for atom in output_atoms if atom.content == "喜欢咖啡").expires_at == expiry
    assert all(atom.content != "已经过期" for atom in output_atoms)
    await service.rollback_selected_merge(operation["id"], actor="webui:a")
    assert (await finish(service, operation["id"]))["status"] == "rolled_back"
    restored_atoms = await service.engine.snapshot_archived_atom_lifecycle(first)
    assert [(a["content"], a["expires_at"]) for a in restored_atoms] == [(a["content"], a["expires_at"]) for a in original_atoms]


@pytest.mark.asyncio
async def test_fact_expired_after_preview_is_not_recreated(service):
    service.engine.atom_enabled = True
    atom = MemoryAtom(parent_memory_id=0, content="喜欢咖啡", expires_at=time.time()+3600)
    ids = [await add(service, atoms=[atom]), await add(service, "喜欢读书")]
    preview = await service.preview_selected_merge(ids, actor="webui:a")
    await service.engine.db_connection.execute("UPDATE memory_atoms SET expires_at=1 WHERE parent_memory_id=?", (ids[0],))
    await service.engine.db_connection.commit()
    with pytest.raises(ValueError, match="过期|变化"):
        await execute(service, preview)


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["result", "source"])
async def test_rollback_refuses_newer_edits_without_touching_any_member(service, target):
    ids, preview = await prepare(service)
    operation = await execute(service, preview)
    edit_id = operation["result"]["new_memory_id"] if target == "result" else ids[0]
    await service.engine.update_memory(edit_id, {"metadata": {"notes": "later edit"}})
    before = [await service.snapshot(memory_id) for memory_id in [*ids, operation["result"]["new_memory_id"]]]
    with pytest.raises(ValueError, match="编辑|移动"):
        await service.rollback_selected_merge(operation["id"], actor="webui:a")
    assert [await service.snapshot(memory_id) for memory_id in [*ids, operation["result"]["new_memory_id"]]] == before


@pytest.mark.asyncio
async def test_failed_archive_compensates_owned_output_and_leaves_sources_active(service, monkeypatch):
    ids, preview = await prepare(service)
    archive = service.engine.archive_memories

    async def fail_sources(values, **kwargs):
        if values == ids:
            raise RuntimeError("source archive failed")
        return await archive(values, **kwargs)

    monkeypatch.setattr(service.engine, "archive_memories", fail_sources)
    operation = await execute(service, preview)
    assert operation["status"] == "failed"
    assert (await service.snapshot(operation["result"]["new_memory_id"]))["metadata"]["status"] == "archived"
    for memory_id in ids:
        assert (await service.snapshot(memory_id))["metadata"]["status"] == "active"


@pytest.mark.asyncio
async def test_add_failure_after_primary_commit_recovers_tagged_draft(service, monkeypatch):
    ids, preview = await prepare(service)
    add_memory = service.engine.add_memory

    async def fail_after_add(**kwargs):
        await add_memory(**kwargs)
        raise RuntimeError("response lost after commit")

    monkeypatch.setattr(service.engine, "add_memory", fail_after_add)
    operation = await execute(service, preview)
    assert operation["status"] == "failed"
    async with service.engine.db_connection.execute("SELECT metadata FROM documents") as cursor:
        metadata = [json.loads(row[0]) for row in await cursor.fetchall()]
    assert sum(row["status"] == "active" for row in metadata) == len(ids)
    assert sum(row["status"] == "archived" for row in metadata) == 1


@pytest.mark.asyncio
async def test_queued_cancel_does_not_change_memories(service):
    ids, preview = await prepare(service)
    service._job_semaphore = asyncio.Semaphore(0)
    await service.execute_selected_merge(preview["operation_id"], preview["confirmation_token"], actor="webui:a")
    result = await service.cancel_selected_merge(preview["operation_id"], actor="webui:a")
    assert result["status"] == "cancelled"
    for memory_id in ids:
        assert (await service.snapshot(memory_id))["metadata"]["status"] == "active"


@pytest.mark.asyncio
async def test_cancel_in_commit_settles_the_whole_operation(service, monkeypatch):
    ids, preview = await prepare(service)
    entered, resume = asyncio.Event(), asyncio.Event()
    add_memory = service.engine.add_memory

    async def waiting_add(**kwargs):
        entered.set()
        await resume.wait()
        return await add_memory(**kwargs)

    monkeypatch.setattr(service.engine, "add_memory", waiting_add)
    await service.execute_selected_merge(preview["operation_id"], preview["confirmation_token"], actor="webui:a")
    await asyncio.wait_for(entered.wait(), 5)
    cancelling = asyncio.create_task(service.cancel_selected_merge(preview["operation_id"], actor="webui:a"))
    await asyncio.sleep(0)
    resume.set()
    status = await asyncio.wait_for(cancelling, 10)
    assert status["status"] == "completed" and status["can_rollback"]
    for memory_id in ids:
        assert (await service.snapshot(memory_id))["metadata"]["status"] == "archived"


@pytest.mark.asyncio
async def test_failed_rollback_is_retryable_without_repeating_model_generation(service, monkeypatch):
    ids, preview = await prepare(service)
    operation = await execute(service, preview)
    restore = service.engine.restore_memory
    fail_once = True

    async def fail_second(memory_id):
        nonlocal fail_once
        if memory_id == ids[1] and fail_once:
            fail_once = False
            raise RuntimeError("embedding provider failed")
        return await restore(memory_id)

    monkeypatch.setattr(service.engine, "restore_memory", fail_second)
    await service.rollback_selected_merge(operation["id"], actor="webui:a")
    assert (await finish(service, operation["id"]))["status"] == "rollback_failed"
    await service.rollback_selected_merge(operation["id"], actor="webui:a")
    assert (await finish(service, operation["id"]))["status"] == "rolled_back"
    service.processor.merge_memories.assert_awaited_once()


@pytest.mark.asyncio
async def test_startup_preserves_unrun_plan_and_does_not_repeat_model(service):
    _, preview = await prepare(service)
    await service.store.update(preview["operation_id"], status="queued")
    fresh = MemoryAdministration(service.engine, service.config, service.processor)
    await fresh.initialize()
    assert (await fresh.store.get(preview["operation_id"]))["status"] == "interrupted"
    service.processor.merge_memories.assert_awaited_once()
