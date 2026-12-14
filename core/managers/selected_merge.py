"""Source-bound, reviewable merges using the administration recovery journal."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import math
import secrets
import time

from astrbot.api import logger

from ...storage.administration_store import (
    AdministrationCapacityError,
    AdministrationRecordError,
)
from ..atom_evidence import live_atoms_for_parent
from ..memory_groups import merge_group_metadata
from ..processors.atom_classifier import classify_atoms
from .consolidation_manager import MemoryConsolidationManager
from .memory_mutation import (
    memory_mutation_guard,
    memory_mutation_task,
    settle_memory_mutation_task,
)


class SelectedMergeMixin:
    """Preview first; keep original IDs and provenance available for rollback."""

    def _merge_manager(self):
        return MemoryConsolidationManager(self.engine, self.processor, self.config)

    async def _selected_merge_failure(self, operation, status, error):
        """An exhausted quota must not prevent publishing the recovery state."""
        try:
            await self.store.update(operation["id"], status=status,
                                    result={**operation.get("result", {}), "error": error})
        except AdministrationCapacityError:
            await self.store.update(operation["id"], status=status)

    @staticmethod
    def _validate_selected_merge_log(operation):
        from .memory_administration import fingerprint, valid_memory_id, valid_snapshot

        payload, result = operation.get("payload"), operation.get("result")
        if operation.get("corrupt_fields") or not isinstance(payload, dict) or not isinstance(result, dict):
            raise AdministrationRecordError("合并日志损坏，已保留记录等待核验")
        members = payload.get("members")
        if (not isinstance(members, list) or not 2 <= len(members) <= 20
                or not isinstance(payload.get("summary"), str) or not payload["summary"].strip()
                or not isinstance(payload.get("key_facts"), list)
                or any(not isinstance(fact, str) for fact in payload["key_facts"])
                or not isinstance(payload.get("topics"), list)
                or any(not isinstance(topic, str) for topic in payload["topics"])):
            raise AdministrationRecordError("合并预览日志损坏，已保留记录等待核验")
        ids = []
        for member in members:
            if (not isinstance(member, dict) or not valid_memory_id(member.get("memory_id"))
                    or not isinstance(member.get("document_id"), str) or not member["document_id"]
                    or not valid_snapshot(member.get("before"))
                    or fingerprint(member["before"]) != member.get("fingerprint")
                    or not isinstance(member.get("live_facts"), list) or not member["live_facts"]
                    or any(not isinstance(fact, str) for fact in member["live_facts"])):
                raise AdministrationRecordError("合并来源日志损坏，已保留记录等待核验")
            ids.append(member["memory_id"])
        if len(set(ids)) != len(ids):
            raise AdministrationRecordError("合并来源日志含重复 ID")
        importance = payload.get("importance")
        if (isinstance(importance, bool) or not isinstance(importance, (int, float))
                or not math.isfinite(importance) or not 0 <= importance <= 1):
            raise AdministrationRecordError("合并预览重要性日志损坏")
        if result.get("new_memory_id") is not None and (
                not valid_memory_id(result["new_memory_id"])
                or not isinstance(result.get("new_document_id"), str)
                or not valid_snapshot(result.get("after"))
                or fingerprint(result["after"]) != result.get("new_fingerprint")):
            raise AdministrationRecordError("合并结果快照损坏，已保留记录等待核验")
        if operation.get("status") in ("completed", "rollback_queued", "rollback_running", "rollback_failed", "rolled_back"):
            fingerprints = result.get("source_fingerprints")
            if (result.get("new_memory_id") is None or not isinstance(fingerprints, dict)
                    or set(fingerprints) != {str(value) for value in ids}
                    or any(not isinstance(value, str) or len(value) != 64 for value in fingerprints.values())):
                raise AdministrationRecordError("合并归档凭据损坏，已保留记录等待核验")

    async def _selected_merge_members(self, ids):
        from .memory_administration import fingerprint, valid_snapshot

        manager = self._merge_manager()
        await manager._assert_writes_finished(ids)
        document_ids = await self._deletion_document_ids(ids)
        members = []
        for memory_id in ids:
            before = await self.snapshot(memory_id)
            if (not valid_snapshot(before) or (before["metadata"].get("status") or "active") != "active"
                    or str(memory_id) not in document_ids):
                raise ValueError("只能合并当前有效且已完成写入的记忆")
            if before["metadata"].get("has_source") and not before["source_messages"]:
                raise ValueError("合并来源原文缺失，请先修复来源")
            # Apply the same per-source budget as correction and deletion recovery.
            self.store._encode({"before": before})
            facts = await self.engine.resolve_live_facts(memory_id, before["text"], before["metadata"])
            if not facts:
                raise ValueError("合并来源的事实已过期或撤回")
            members.append({"memory_id": memory_id, "document_id": document_ids[str(memory_id)],
                            "before": before, "fingerprint": fingerprint(before), "live_facts": facts})
        groups = manager._group_by_session([
            {"id": member["memory_id"], "metadata": member["before"]["metadata"]}
            for member in members
        ])
        if len(groups) != 1 or len(groups[0]) != len(ids):
            raise ValueError("合并记忆必须来自相同作用域、人格和真实来源会话")
        # Validate raw source provenance too, including explicit mixed sessions.
        manager._combine_sources(groups[0], {
            member["memory_id"]: {**member["before"], "content": member["before"]["text"]}
            for member in members
        }, {})
        return members

    async def _check_selected_merge_members(self, saved):
        current = await self._selected_merge_members([member["memory_id"] for member in saved])
        for old, new in zip(saved, current):
            if any(old[key] != new[key] for key in ("document_id", "fingerprint", "live_facts")):
                raise ValueError("合并来源或有效事实已变化，请重新预览")
        return current

    async def preview_selected_merge(self, memory_ids, *, actor="webui"):
        return await self._track_job_preparation(self._preview_selected_merge, memory_ids, actor=actor)

    async def _preview_selected_merge(self, memory_ids, *, actor):
        self.require("merge")
        if not isinstance(memory_ids, list) or not 2 <= len(memory_ids) <= 20:
            raise ValueError("请选择 2–20 条不同的记忆")
        ids = self.ids(memory_ids, 20)
        if len(ids) != len(memory_ids) or len(ids) < 2 or any(value > 2**63 - 1 for value in ids):
            raise ValueError("请选择 2–20 条不同的记忆")
        if self.processor is None or not callable(getattr(self.processor, "merge_memories", None)):
            raise ValueError("总结 Provider 未就绪")
        await self.initialize()
        async with memory_mutation_guard(self.engine):
            members = await self._selected_merge_members(ids)
        # Never send expired facts hidden in old summaries, topics or persona text.
        inputs = [{"id": member["memory_id"], "content": "\n".join(member["live_facts"]),
                   "metadata": {"persona_summary": "\n".join(member["live_facts"]),
                                "key_facts": member["live_facts"], "topics": []}}
                  for member in members]
        budget = min(200000, max(1000, int(self.option("memory_consolidation.merge_input_char_budget", 12000))))
        if sum(2 * len(item["content"]) for item in inputs) > budget:
            raise ValueError("选中记忆超过合并输入预算，请减少选择")
        merged = await asyncio.wait_for(self.processor.merge_memories(inputs),
                                       timeout=self.option("memory_administration.llm_timeout_seconds", 45))
        if (not isinstance(merged, dict) or merged.get("skipped_ids") or merged.get("truncated_ids")
                or ("merged_ids" in merged and set(merged["merged_ids"]) != set(ids))):
            raise ValueError("合并未完整覆盖全部来源，请减少选择后重新预览")
        summary, facts, topics = merged.get("summary"), merged.get("key_facts", []), merged.get("topics", [])
        if (not isinstance(summary, str) or not 1 <= len(summary.strip()) <= 12000
                or not isinstance(facts, list) or len(facts) > 40
                or any(not isinstance(fact, str) or not fact.strip() or len(fact) > 2000 for fact in facts)
                or not isinstance(topics, list) or len(topics) > 40
                or any(not isinstance(topic, str) or len(topic) > 500 for topic in topics)):
            raise ValueError("合并预览正文或事实格式无效")
        importance = merged.get("importance", .5)
        if isinstance(importance, bool) or not isinstance(importance, (float, int)) or not math.isfinite(importance):
            raise ValueError("合并预览重要性无效")
        payload = {"members": members, "summary": summary.strip(), "key_facts": facts,
                   "topics": topics, "importance": max(0., min(1., importance))}
        async with memory_mutation_guard(self.engine):
            self.require("merge")
            await self._check_selected_merge_members(members)
        creating = asyncio.create_task(self._create("selected_merge", actor, payload, "preview"))
        operation_id = None
        try:
            try:
                operation_id = await asyncio.shield(creating)
            except asyncio.CancelledError:
                operation_id = await settle_memory_mutation_task(creating)
                raise
            token = secrets.token_urlsafe(32)
            async with self.store.connection(write=True) as db:
                await db.execute("UPDATE memory_admin_operations SET token_hash=?,token_expires=?,token_actor=? WHERE id=? AND status='preview'",
                                 (hashlib.sha256(token.encode()).hexdigest(), time.time()+300, actor, operation_id))
            self._assert_jobs_open()
        except BaseException:
            if operation_id is not None:
                await settle_memory_mutation_task(asyncio.create_task(self.store.remove(operation_id)))
            raise
        return {"operation_id": operation_id, "kind": "selected_merge", "status": "preview", "memory_ids": ids,
                "old_contents": [{"memory_id": member["memory_id"], "content": "\n".join(member["live_facts"])} for member in members],
                "new_content": payload["summary"], "key_facts": facts, "topics": topics,
                "confirmation_token": token, "expires_in": 300}

    async def execute_selected_merge(self, operation_id, token, *, actor="webui"):
        return await self._track_job_preparation(self._execute_selected_merge, operation_id, token, actor=actor)

    async def _execute_selected_merge(self, operation_id, token, *, actor):
        self.require("merge")
        if not isinstance(token, str) or not token or len(token) > 200:
            raise ValueError("确认凭据无效")
        async with memory_mutation_guard(self.engine):
            operation = await self._owned(operation_id, actor, "selected_merge")
            await self._check_selected_merge_members(operation["payload"]["members"])
            async with self.store.connection(write=True) as db:
                cursor = await db.execute(
                    "UPDATE memory_admin_operations SET token_hash=NULL,token_expires=NULL,status='queued' "
                    "WHERE id=? AND status='preview' AND token_hash=? AND token_actor=? AND token_expires>?",
                    (operation_id, hashlib.sha256(token.encode()).hexdigest(), actor, time.time()))
                if cursor.rowcount != 1:
                    raise ValueError("确认凭据已过期、已使用或不匹配")
        try:
            self._launch_job(operation_id, runner=self._run_selected_merge)
        except BaseException:
            await settle_memory_mutation_task(asyncio.create_task(self.store.update(operation_id, status="interrupted")))
            raise
        return {"operation_id": operation_id, "kind": "selected_merge", "status": "queued"}

    async def _run_selected_merge(self, operation_id):
        try:
            if not hasattr(self, "_job_semaphore"):
                self._job_semaphore = asyncio.Semaphore(1)
            async with self._job_semaphore:
                self._assert_jobs_open()
                async with memory_mutation_guard(self.engine):
                    operation = await self.store.get(operation_id)
                    if operation["status"] not in ("queued", "rollback_queued"):
                        return
                    rollback = operation["status"] == "rollback_queued"
                    if not rollback:
                        self.require("merge")
                    function = self._commit_selected_merge_rollback if rollback else self._commit_selected_merge
                    # Once a write unit starts, finish its journal/compensation before cancellation propagates.
                    task = memory_mutation_task(self.engine, function(operation), track=False)
                    try:
                        await asyncio.shield(task)
                    except asyncio.CancelledError:
                        await settle_memory_mutation_task(task)
                        raise
        except asyncio.CancelledError:
            await settle_memory_mutation_task(asyncio.create_task(self.store.update(
                operation_id, status="interrupted" if self._closing else "cancelled", expected_status=("queued",))))
            raise
        except Exception as exc:  # noqa: BLE001 -- preserve failed writes and recovery evidence
            logger.exception("选中记忆合并操作 %s 未完成", operation_id)
            async with memory_mutation_guard(self.engine):
                operation = await self.store.get(operation_id, tolerate_corruption=True)
                if operation and operation["status"] not in ("completed", "rolled_back"):
                    if operation["status"] in ("rollback_queued", "rollback_running"):
                        await self._selected_merge_failure(operation, "rollback_failed", str(exc)[:500])
                    else:
                        await self._recover_selected_merge(operation, str(exc)[:500])

    async def _selected_merge_atoms(self, members, payload, scope):
        if not self.engine.atom_enabled:
            return []
        source_lifecycle = {}
        for member in members:
            metadata = member["before"]["metadata"]
            rows = await self.engine.atom_store.get_by_parent(member["memory_id"]) if self.engine.atom_store else []
            live = live_atoms_for_parent(rows, metadata)
            if not rows and not metadata.get("atom_types"):
                live = classify_atoms(member["live_facts"], session_id=metadata.get("session_id"),
                                      persona_id=metadata.get("persona_id"))
            for atom in live:
                previous = source_lifecycle.get(atom.content)
                if previous is None or atom.expires_at < previous.expires_at:
                    source_lifecycle[atom.content] = atom
        # The output facts/topics are the confirmed model plan. Do not inject
        # every live source atom into the merged record if the preview omitted it.
        output_atoms = classify_atoms(payload["key_facts"], topics=payload["topics"],
            parent_importance=payload["importance"], session_id=scope.get("session_id"),
            persona_id=scope.get("persona_id"))
        preserved = []
        for atom in output_atoms:
            previous = source_lifecycle.get(atom.content)
            if previous is not None:
                for field in ("created_at", "last_accessed_at", "last_reinforced_at", "event_time",
                              "ttl_days", "expires_at", "reinforcement_count", "status", "decay_type",
                              "confidence", "entities"):
                    setattr(atom, field, copy.deepcopy(getattr(previous, field)))
            preserved.append(atom)
        return preserved

    async def _commit_selected_merge(self, operation):
        from .memory_administration import fingerprint

        self._validate_selected_merge_log(operation)
        payload, operation_id = operation["payload"], operation["id"]
        members = await self._check_selected_merge_members(payload["members"])
        await self.store.update(operation_id, status="running", result={"phase": "writing", "completed": 0})
        scope = members[0]["before"]["metadata"]
        metadata = {"selected_merge_operation_id": operation_id, "consolidated_from": [m["memory_id"] for m in members],
                    "consolidated_at": time.time(), "summary_schema_version": "v2", "canonical_summary": payload["summary"],
                    "persona_summary": payload["summary"], "key_facts": payload["key_facts"], "topics": payload["topics"]}
        sources = self._merge_manager()._combine_sources(
            [{"id": member["memory_id"]} for member in members],
            {member["memory_id"]: member["before"] for member in members}, metadata)
        metadata.update(merge_group_metadata(member["before"]["metadata"] for member in reversed(members)))
        self.store._encode({"after": {"text": payload["summary"], "metadata": metadata, "source_messages": sources}})
        atoms = await self._selected_merge_atoms(members, payload, scope)
        new_id = await self.engine.add_memory(content=payload["summary"], session_id=scope.get("session_id"),
            persona_id=scope.get("persona_id"), importance=payload["importance"], metadata=metadata,
            source_messages=sources or None, atoms=atoms, preserve_atom_lifecycle=True)
        await self._merge_manager()._assert_writes_finished([new_id])
        await self._check_selected_merge_members(payload["members"])
        after = await self.snapshot(new_id)
        new_uuid = (await self._deletion_document_ids([new_id])).get(str(new_id))
        result = {"phase": "archiving", "completed": 0, "new_memory_id": new_id, "new_document_id": new_uuid,
                  "after": after, "new_fingerprint": fingerprint(after),
                  "source_fingerprints": {str(member["memory_id"]): "0"*64 for member in members}}
        await self.store.update(operation_id, status="prepared_merge", result=result)

        async def archive_receipt(connection, ids):
            if set(ids) != {member["memory_id"] for member in members}:
                raise ValueError("来源归档不完整，已保留原记忆")
            fingerprints = {}
            for memory_id in ids:
                async with connection.execute("SELECT d.text,d.metadata,s.source_json FROM documents d LEFT JOIN memory_sources s ON s.memory_id=d.id WHERE d.id=?", (memory_id,)) as cursor:
                    row = await cursor.fetchone()
                fingerprints[str(memory_id)] = fingerprint({"text": row[0], "metadata": json.loads(row[1]),
                                                            "source_messages": json.loads(row[2]) if row[2] else []})
            result.update(phase="completed", completed=len(ids), source_fingerprints=fingerprints)
            if await self.store.update_in_transaction(connection, operation_id, status="completed", result=result,
                                                      expected_status=("prepared_merge",)) != 1:
                raise ValueError("合并任务状态已变化")

        if await self.engine.archive_memories([m["memory_id"] for m in members], recovery_operation_id=operation_id,
                                              record_recovery=archive_receipt) != len(members):
            raise ValueError("来源归档未完成，已保留合并与原记忆")

    async def _selected_merge_output(self, operation):
        from .memory_administration import fingerprint

        result = operation["result"]
        new_id = result.get("new_memory_id")
        if new_id is None:
            raise ValueError("合并结果尚未创建")
        snapshot = await self.snapshot(new_id)
        ids = await self._deletion_document_ids([new_id])
        if ids.get(str(new_id)) != result.get("new_document_id") or fingerprint(snapshot) != result.get("new_fingerprint"):
            raise ValueError("合并结果已被编辑、移动或删除，不能整批撤销")
        return snapshot

    @staticmethod
    def _restored_selected_merge_source(current, before, operation_id):
        from .memory_administration import fingerprint

        if current is None or (current["metadata"].get("status") or "active") != "active":
            return False
        normalized = copy.deepcopy(current)
        metadata = normalized["metadata"]
        if metadata.get("recovery_operation_id") != operation_id:
            return False
        for key in ("status", "archived_at", "restored_at", "archived_atom_lifecycle", "recovery_operation_id"):
            if key in before["metadata"]:
                metadata[key] = before["metadata"][key]
            else:
                metadata.pop(key, None)
        return fingerprint(normalized) == fingerprint(before)

    async def _check_selected_merge_rollback_sources(self, operation):
        from .memory_administration import fingerprint

        result, members = operation["result"], operation["payload"]["members"]
        uuids = await self._deletion_document_ids([m["memory_id"] for m in members])
        for member in members:
            memory_id = member["memory_id"]
            current = await self.snapshot(memory_id)
            if uuids.get(str(memory_id)) != member["document_id"]:
                raise ValueError("合并来源已删除或替换，不能整批撤销")
            archived = fingerprint(current) == result.get("source_fingerprints", {}).get(str(memory_id))
            restored = self._restored_selected_merge_source(current, member["before"], operation["id"])
            if not archived and not restored:
                raise ValueError("合并来源已被编辑或移动，不能整批撤销")

    async def rollback_selected_merge(self, operation_id, *, actor="webui"):
        return await self._track_job_preparation(self._rollback_selected_merge, operation_id, actor=actor)

    async def _rollback_selected_merge(self, operation_id, *, actor):
        async with memory_mutation_guard(self.engine):
            operation = await self._owned(operation_id, actor, "selected_merge")
            if operation["status"] not in ("completed", "rollback_failed"):
                raise ValueError("当前合并操作不能撤销")
            await self._selected_merge_output(operation)
            await self._check_selected_merge_rollback_sources(operation)
            await self.store.update(operation_id, status="rollback_queued")
        try:
            self._launch_job(operation_id, runner=self._run_selected_merge)
        except BaseException:
            await settle_memory_mutation_task(asyncio.create_task(self.store.update(operation_id, status="rollback_failed")))
            raise
        return {"operation_id": operation_id, "kind": "selected_merge", "status": "rollback_queued"}

    async def _commit_selected_merge_rollback(self, operation):
        operation_id, result = operation["id"], operation["result"]
        await self._selected_merge_output(operation)
        await self._check_selected_merge_rollback_sources(operation)
        result = {**result, "phase": "restoring", "completed": 0}
        await self.store.update(operation_id, status="rollback_running", result=result)
        for member in operation["payload"]["members"]:
            if not await self.engine.restore_memory(member["memory_id"]):
                raise ValueError("来源恢复尚未完整完成，可重试整批撤销")
            result["completed"] += 1
            await self.store.update(operation_id, result=result)

        async def receipt(connection, ids):
            if ids != [result["new_memory_id"]]:
                raise ValueError("合并结果归档失败")
            result.update(phase="rolled_back")
            if await self.store.update_in_transaction(connection, operation_id, status="rolled_back", result=result,
                                                       expected_status=("rollback_running",)) != 1:
                raise ValueError("合并撤销任务状态已变化")

        # Retain the generated draft as an archive; original IDs and their absolute TTLs are restored.
        if await self.engine.archive_memories([result["new_memory_id"]], record_recovery=receipt) != 1:
            raise ValueError("原记忆已恢复，但合并结果归档未完成，可重试撤销")
        self.engine._invalidate_search_cache()

    async def cancel_selected_merge(self, operation_id, *, actor="webui"):
        operation = await self._owned(operation_id, actor, "selected_merge", allow_expired=True)
        if operation["status"] not in ("queued", "running", "rollback_queued", "rollback_running"):
            raise ValueError("当前合并任务不能取消")
        task = self._jobs.get(operation_id)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        # An in-flight commit is deliberately settled before reporting its real result.
        await self.store.update(operation_id, status="cancelled", expected_status=("queued",))
        await self.store.update(operation_id, status="completed", expected_status=("rollback_queued",))
        return await self.selected_merge_status(operation_id, actor=actor)

    async def selected_merge_status(self, operation_id, *, actor="webui"):
        operation = await self._owned(operation_id, actor, "selected_merge", allow_expired=True)
        result = operation["result"]
        return {"operation_id": operation_id, "kind": "selected_merge", "status": operation["status"],
                "phase": result.get("phase", operation["status"]), "total": len(operation["payload"]["members"]),
                "completed": result.get("completed", 0),
                "can_cancel": operation["status"] in ("queued", "running", "rollback_queued", "rollback_running"),
                "can_rollback": operation["status"] in ("completed", "rollback_failed") and operation["expires_at"] > time.time(),
                "result": {key: value for key, value in result.items() if key not in ("after", "source_fingerprints")}}

    async def _recover_selected_merge(self, operation, error="合并任务已中断"):
        """Compensate only an owned draft whose original sources remain intact."""
        from .memory_administration import fingerprint

        operation_id = operation["id"]
        try:
            self._validate_selected_merge_log(operation)
            members = operation["payload"]["members"]
            # Recovery never assumes that an integer ID still names the original document.
            uuids = await self._deletion_document_ids([member["memory_id"] for member in members])
            for member in members:
                if (uuids.get(str(member["memory_id"])) != member["document_id"]
                        or fingerprint(await self.snapshot(member["memory_id"])) != member["fingerprint"]):
                    raise ValueError("合并来源状态不明，保留全部副本等待核验")
            async with self.engine.db_connection.execute(
                "SELECT id FROM documents WHERE CASE WHEN json_valid(metadata) THEN json_extract(metadata,'$.selected_merge_operation_id') END=? LIMIT 3",
                (operation_id,),
            ) as cursor:
                candidates = [row[0] for row in await cursor.fetchall()]
            if len(candidates) > 1:
                raise ValueError("合并结果存在多个副本，保留全部记录等待核验")
            if candidates:
                candidate = candidates[0]
                if operation["result"].get("new_memory_id") is not None:
                    await self._selected_merge_output(operation)
                else:
                    # No published output receipt yet: a newer edit must not be
                    # mistaken for the owned draft merely because it kept its tag.
                    current = await self.snapshot(candidate)
                    expected = operation["payload"]
                    meta = current["metadata"] if current else {}
                    first = members[0]["before"]["metadata"]
                    if (current is None or current["text"] != expected["summary"]
                            or any(meta.get(key) != first.get(key) for key in ("session_id", "persona_id"))
                            or any(meta.get(key) != expected[key] for key in ("key_facts", "topics"))
                            or meta.get("persona_summary") != expected["summary"]
                            or meta.get("canonical_summary") != expected["summary"]
                            or meta.get("consolidated_from") != [m["memory_id"] for m in members]):
                        raise ValueError("合并草稿已发生变化，保留全部副本等待核验")
                await self._merge_manager()._assert_writes_finished(candidates)
                current = await self.snapshot(candidate)
                if ((current["metadata"].get("status") or "active") == "active"
                        and await self.engine.archive_memories(candidates) != 1):
                    raise ValueError("合并草稿归档失败，保留来源与草稿等待核验")
            await self._selected_merge_failure(operation, "failed", error)
        except Exception as exc:  # noqa: BLE001 -- ambiguous journals never authorize destructive cleanup
            await self._selected_merge_failure(operation, "needs_review", str(exc)[:500])

    async def _reconcile_selected_merges(self):
        async with self.store.connection() as db:
            rows = await (await db.execute(
                "SELECT * FROM memory_admin_operations WHERE kind='selected_merge' AND status IN "
                "('queued','running','prepared_merge','rollback_queued','rollback_running')"
            )).fetchall()
        for row in rows:
            operation = self.store.decode(row, tolerate_corruption=True)
            if operation["status"] in ("rollback_queued", "rollback_running"):
                await self.store.update(operation["id"], status="rollback_failed")
            elif operation["status"] == "queued":
                await self.store.update(operation["id"], status="interrupted")
            else:
                await self._recover_selected_merge(operation)
