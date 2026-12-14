"""Bounded summary jobs and idle polling using recorded response boundaries."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
import time
import uuid
from collections import OrderedDict
from pathlib import Path

from astrbot.api import logger
from astrbot.api.platform import MessageType

from .. import passive_group_capture
from ..memory_scope import is_event_memory_allowed, resolve_memory_scope
from ..utils import get_now_datetime_from_context, get_persona_id
from ..utils.history_alignment import split_summary_windows


def _value(message, key, default=None):
    return message.get(key, default) if isinstance(message, dict) else getattr(message, key, default)


class _BoundaryEvent:
    """Identity captured from a permitted event; never infer it from a session ID."""

    def __init__(self, session_id, boundary):
        self.unified_msg_origin = session_id
        self.boundary = boundary

    def get_sender_id(self): return self.boundary["sender_id"]
    def get_sender_name(self): return self.boundary.get("sender_name", "")
    def get_platform_name(self): return self.boundary["platform"]
    def get_group_id(self): return self.boundary.get("group_id", "")
    def get_message_type(self):
        return MessageType.GROUP_MESSAGE if self.boundary["is_group"] else MessageType.FRIEND_MESSAGE


class SummaryRuntimeManager:
    """One summary per source session, with truthful phase/window progress.

    ``start``/``stop`` own the idle loop. ``request_summary`` returns an operation
    ID immediately; ``summary_status`` is a snapshot and ``wait`` waits for its
    final state. Idle summaries require a persisted boundary from this plugin's
    successful response hook, including exact scope, persona and history version.
    """

    MAX_STATUS_RECORDS = 100
    SHUTDOWN_TIMEOUT_SECONDS = 5.0

    def __init__(self, reflection, data_dir: str | Path | None = None):
        self.reflection = reflection
        self.conversations = reflection.conversation_manager
        self.config = reflection.config_manager
        self.context = reflection.context
        self._jobs: OrderedDict[str, dict] = OrderedDict()
        self._tasks: dict[str, asyncio.Task] = {}
        self._loop_task = None
        self._closing = False
        self._scan_after_id = 0
        self._scan_lock = asyncio.Lock()
        self._budget_lock = asyncio.Lock()
        self._persist_lock = asyncio.Lock()
        self._provider_semaphore = asyncio.Semaphore(1)
        self._budget = {"day": "", "started": 0}
        self._state_path = Path(data_dir) / "idle_summary_state.json" if data_dir else None
        reflection.summary_runtime = self

    def _session_config(self, session_id=None):
        factory = getattr(self.config, "for_session", None)
        return factory(session_id) if session_id and callable(factory) else self.config

    def _option(self, key, default, minimum=1, maximum=10000, *, session_id=None):
        raw = self._session_config(session_id).get("reflection_engine.idle_summary." + key, default)
        try:
            return min(maximum, max(minimum, int(raw))) if not isinstance(raw, bool) else default
        except (TypeError, ValueError, OverflowError):
            return default

    def _routing_fingerprint(self):
        # A saved scope may not be reused after a routing/identity configuration change.
        data = [self.config.get_section(name) for name in ("filtering_settings", "access_control")]
        return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()

    async def start(self) -> None:
        if self._loop_task is not None and not self._loop_task.done():
            return
        self._closing = False
        if self._state_path and self._state_path.exists():
            try:
                saved = await asyncio.to_thread(self._state_path.read_text, encoding="utf-8")
                saved = json.loads(saved)
                if isinstance(saved, dict):
                    if isinstance(saved.get("started"), int):
                        self._budget = {"day": str(saved.get("day", "")), "started": max(0, saved["started"])}
                    self._scan_after_id = max(0, int(saved.get("scan_after_id", 0) or 0))
                    records = saved.get("jobs", [])
                    if isinstance(records, list):
                        for item in records[-self.MAX_STATUS_RECORDS:]:
                            if isinstance(item, dict) and isinstance(item.get("operation_id"), str):
                                if item.get("status") in ("queued", "running"):
                                    item.update(status="interrupted", stage="interrupted", error="插件重启时任务未完成")
                                    item["finished_at"] = time.time()
                                self._jobs[item["operation_id"]] = item
            except (OSError, ValueError):
                # Budget corruption must not accidentally grant a fresh daily allowance.
                self._budget = {"day": self._today(), "started": self._option("max_jobs_per_day", 20)}
                logger.warning("空闲总结预算文件不可读，今天暂停自动总结", exc_info=True)
        await self._persist_state()
        self._loop_task = asyncio.create_task(self._idle_loop())

    async def stop(self) -> None:
        self._closing = True
        tasks = set(self._tasks.values())
        if self._loop_task is not None:
            tasks.add(self._loop_task)
            self._loop_task = None
        # A provider can suppress cancellation. asyncio.wait has a real deadline;
        # wait_for(gather(...)) would wait forever for that provider to unwind.
        for task in tasks:
            task.cancel()
        if tasks:
            finished, pending = await asyncio.wait(tasks, timeout=self.SHUTDOWN_TIMEOUT_SECONDS)
            for task in finished:
                if not task.cancelled():
                    task.exception()
            for operation_id, task in tuple(self._tasks.items()):
                if task in pending:
                    self._jobs[operation_id].update(
                        status="interrupted", stage="interrupted",
                        error="插件关闭时请求未及时结束", finished_at=time.time())
            if pending:
                logger.warning("%d 个总结请求未及时响应取消，停止接收新总结任务", len(pending))
        await self._persist_state()

    def _today(self):
        return get_now_datetime_from_context(self.context).date().isoformat()

    async def _reserve_idle_budget(self) -> bool:
        async with self._budget_lock:
            day = self._today()
            if self._budget["day"] != day:
                self._budget = {"day": day, "started": 0}
            if self._budget["started"] >= self._option("max_jobs_per_day", 20):
                return False
            self._budget["started"] += 1
            await self._persist_state()
            return True

    async def _persist_state(self):
        if self._state_path is None:
            return
        async with self._persist_lock:
            payload = json.dumps({
                **self._budget,
                "scan_after_id": self._scan_after_id,
                "jobs": list(self._jobs.values())[-self.MAX_STATUS_RECORDS:],
            }, ensure_ascii=False, default=str)
            def write():
                self._state_path.parent.mkdir(parents=True, exist_ok=True)
                temporary = self._state_path.with_suffix(".tmp")
                temporary.write_text(payload, encoding="utf-8")
                os.replace(temporary, self._state_path)
            await asyncio.to_thread(write)

    async def remember_boundary(self, event, response, total_messages, revision):
        """Persist an exact completed reply boundary while its real event exists."""
        if revision is None or not is_event_memory_allowed(self.config, event):
            return False
        session_id = str(event.unified_msg_origin)
        if not isinstance(_value(response, "id"), int) or _value(response, "role") != "assistant":
            return False
        tail = await self.conversations.get_messages_range(session_id, max(0, total_messages - 1), total_messages)
        if len(tail) != 1 or _value(tail[0], "id") != _value(response, "id"):
            return False
        def call(name):
            method = getattr(event, name, None)
            value = method() if callable(method) else ""
            return str(value or "")
        persona = await get_persona_id(self.context, event)
        if persona is not None and not isinstance(persona, str):
            return False
        boundary = {
            "version": 1, "revision": revision, "end_index": total_messages,
            "completed_message_id": _value(response, "id"),
            "completed_at": time.time(), "persona_id": persona,
            "memory_scope": resolve_memory_scope(self.config, event) or session_id,
            "platform": call("get_platform_name"), "sender_id": call("get_sender_id"),
            "sender_name": call("get_sender_name"), "group_id": call("get_group_id"),
            "is_group": event.get_message_type() == MessageType.GROUP_MESSAGE,
            "routing_fingerprint": self._routing_fingerprint(),
        }
        return await self.reflection._write_summary_state(session_id, {"summary_boundary": boundary}, revision)

    async def _allowed_boundary(self, session_id, boundary):
        required = ("persona_id", "memory_scope", "revision", "end_index", "completed_message_id", "completed_at", "platform", "sender_id", "is_group")
        if not isinstance(boundary, dict) or boundary.get("version") != 1 or any(key not in boundary for key in required):
            raise ValueError("尚无完整回复边界，请等待本插件记录一次正常回复")
        if boundary.get("routing_fingerprint") != self._routing_fingerprint():
            raise ValueError("记忆作用域配置已变化，请等待一次新回复")
        event = _BoundaryEvent(session_id, boundary)
        if not is_event_memory_allowed(self.config, event):
            raise ValueError("该会话当前不允许记录记忆")
        current_persona = await get_persona_id(self.context, event)
        if current_persona != boundary["persona_id"]:
            raise ValueError("当前人格已变化，请等待一次新回复")
        if not await passive_group_capture.is_session_enabled(session_id) or not await passive_group_capture.is_plugin_enabled_for_session(session_id):
            raise ValueError("该会话已停用插件或会话服务")
        if (resolve_memory_scope(self.config, event) or session_id) != boundary["memory_scope"]:
            raise ValueError("会话记忆作用域已变化")
        return boundary

    def summary_status(self, operation_id: str | None = None, *, session_id: str | None = None):
        if operation_id is not None:
            if operation_id not in self._jobs:
                raise ValueError("总结任务不存在或已过期")
            return copy.deepcopy(self._jobs[operation_id])
        return [copy.deepcopy(job) for job in reversed(self._jobs.values()) if session_id is None or job["session_id"] == session_id]

    async def wait(self, operation_id: str):
        task = self._tasks.get(operation_id)
        if task is not None:
            await asyncio.shield(task)
        return self.summary_status(operation_id)

    async def request_summary(self, session_id: str, message_count: int | None = None, *, event=None, trigger="manual") -> dict:
        if self._closing or self.reflection._shutting_down:
            raise ValueError("插件正在关闭")
        if trigger not in ("manual", "idle"):
            raise ValueError("总结触发方式无效")
        if not isinstance(session_id, str) or not session_id:
            raise ValueError("必须指定来源会话")
        if trigger == "idle" and not self._session_config(session_id).get("reflection_engine.idle_summary.enabled", False):
            return {"status": "skipped", "reason": "该会话未启用空闲总结", "session_id": session_id}
        if message_count is not None and (isinstance(message_count, bool) or not isinstance(message_count, int) or not 2 <= message_count <= 10000):
            raise ValueError("消息数必须是 2–10000 的整数")
        async with self.reflection._storage_state_lock:
            if session_id in self.reflection._storage_sessions_inflight:
                existing = next((job for job in self._jobs.values() if job["session_id"] == session_id and job["status"] in ("queued", "running")), None)
                return copy.deepcopy(existing) if existing else {"status": "busy", "session_id": session_id}
            if len(self._tasks) >= 16:
                raise ValueError("总结队列已满，请等待现有任务完成")
            self.reflection._storage_sessions_inflight.add(session_id)
        try:
            revision = await self.reflection._read_revision(session_id)
            if revision is None:
                raise ValueError("宿主缺少安全的会话版本接口")
            boundary = await self.conversations.get_session_metadata(session_id, "summary_boundary", None)
            if event is not None:
                if event.unified_msg_origin != session_id or not is_event_memory_allowed(self.config, event):
                    raise ValueError("该事件不允许总结指定会话")
                if not await passive_group_capture.is_session_enabled(session_id) or not await passive_group_capture.is_plugin_enabled_for_session(session_id):
                    raise ValueError("该会话已停用插件或会话服务")
                persona = await get_persona_id(self.context, event)
                scope = resolve_memory_scope(self.config, event) or session_id
            else:
                boundary = await self._allowed_boundary(session_id, boundary)
                persona, scope = boundary["persona_id"], boundary["memory_scope"]
            total = await self.conversations.store.get_message_count(session_id)
            cursor = await self.conversations.get_session_metadata(session_id, "last_summarized_index", 0)
            cursor = max(0, min(total, int(cursor or 0)))
            start = max(0, total - message_count) if message_count is not None else cursor
            end = total
            if trigger == "idle":
                if boundary["revision"] != revision or boundary["end_index"] != total:
                    raise ValueError("回复边界后出现了新消息或历史变化")
                if time.time() - float(boundary["completed_at"]) < self._option("idle_minutes", 30, session_id=session_id) * 60:
                    raise ValueError("会话尚未达到空闲时间")
                end = min(total, start + self._option("max_messages_per_job", 200, 2, 10000, session_id=session_id))
            elif end - start > 10000:
                end = start + 10000  # One request never materializes an unbounded history.
            history = await self.conversations.get_messages_range(session_id, start, end)
            if len(history) != end - start or not await self.reflection._revision_valid(session_id, revision):
                raise ValueError("读取总结范围时会话历史已变化")
            # Keep a complete reply boundary; pending user-only tails remain unsummarized.
            while history and _value(history[-1], "role") != "assistant":
                history.pop()
                end -= 1
            minimum = self._option("min_messages", 4, 2, 10000, session_id=session_id) if trigger == "idle" else 2
            if len(history) < minimum or not any(_value(message, "role") == "user" for message in history):
                return {"status": "skipped", "reason": "没有足够的完整对话需要总结", "session_id": session_id}
            if trigger == "idle":
                cooldown = await self.conversations.get_session_metadata(session_id, "idle_summary_last_started", 0)
                if time.time() - float(cooldown or 0) < self._option("cooldown_minutes", 60, 0, session_id=session_id) * 60:
                    raise ValueError("会话仍在空闲总结冷却中")
                # Check the real last message, not just the saved count.
                tail = await self.conversations.get_messages_range(session_id, total - 1, total)
                if not tail or _value(tail[-1], "id") != boundary["completed_message_id"]:
                    raise ValueError("完整回复边界已失效")
                if not await self._reserve_idle_budget():
                    return {"status": "skipped", "reason": "已达到今日空闲总结预算", "session_id": session_id}
                await self.reflection._write_summary_state(session_id, {"idle_summary_last_started": time.time()}, revision)
            windows = split_summary_windows(history,
                split_by_day=self.config.get("reflection_engine.split_by_day", True),
                idle_gap_minutes=self.config.get("reflection_engine.idle_gap_minutes", 180),
                tz=get_now_datetime_from_context(self.context).tzinfo)
            # A topic/date split can otherwise leave a group window ending in
            # user messages. Coalesce it with the next completed reply window.
            completed_windows, window_start = [], 0
            for _, window_end in windows:
                if _value(history[window_end - 1], "role") == "assistant":
                    completed_windows.append((window_start, window_end))
                    window_start = window_end
            windows = completed_windows
            operation_id = uuid.uuid4().hex
            job = {"operation_id": operation_id, "kind": "summary", "trigger": trigger,
                "session_id": session_id, "status": "queued", "stage": "queued",
                "start_index": start, "end_index": end, "revision": revision,
                "total_windows": len(windows), "completed_windows": 0,
                "total_messages": len(history), "created_at": time.time(), "memory_ids": []}
            self._jobs[operation_id] = job
            for key in list(self._jobs):
                if len(self._jobs) <= self.MAX_STATUS_RECORDS:
                    break
                if key not in self._tasks:
                    self._jobs.pop(key)
            await self._persist_state()
            task = asyncio.create_task(self._run_job(job, history, windows, persona, scope, event, message_count is not None))
            self._tasks[operation_id] = task
            def done_callback(done, key=operation_id):
                self._tasks.pop(key, None)
                if not done.cancelled():
                    error = done.exception()
                    if error:
                        logger.error("总结任务收尾失败", exc_info=error)
            task.add_done_callback(done_callback)
            return copy.deepcopy(job)
        finally:
            if not any(job["session_id"] == session_id and job["status"] in ("queued", "running") for job in self._jobs.values()):
                self.reflection._storage_sessions_inflight.discard(session_id)

    async def _run_job(self, job, history, windows, persona, scope, event, force):
        try:
            async with self._provider_semaphore:
                await self._execute_job(job, history, windows, persona, scope, event, force)
        except asyncio.CancelledError:
            # Cancellation can arrive while queued on the provider semaphore,
            # before _execute_job installs its own finalizer.
            if job["status"] in ("queued", "running"):
                job.update(status="interrupted", stage="interrupted", finished_at=time.time())
                await self._persist_state()
            raise
        finally:
            self.reflection._storage_sessions_inflight.discard(job["session_id"])

    async def _execute_job(self, job, history, windows, persona, scope, event, force):
        job.update(status="running", stage="summarizing")
        await self._persist_state()
        def progress(**values):
            if self._closing and values.get("stage") in ("summarizing", "storing"):
                raise asyncio.CancelledError
            job.update(values)
        try:
            for index, (start, end) in enumerate(windows):
                result = await self.reflection._storage_task(
                    job["session_id"], history[start:end], persona,
                    job["start_index"] + start, job["start_index"] + end, 0,
                    memory_scope=scope, event=event, expected_revision=job["revision"],
                    force=force, progress=progress, trigger=job["trigger"])
                if not result or result.get("status") != "completed":
                    if not await self.reflection._revision_valid(job["session_id"], job["revision"]):
                        raise ValueError("会话历史已变化，本次总结已回滚")
                    raise ValueError("总结窗口未完成，已保留原总结进度")
                job["memory_ids"].append(result["memory_id"])
                job.update(completed_windows=index + 1, stage="window_completed")
                await self._persist_state()
            job.update(status="completed", stage="completed")
        except asyncio.CancelledError:
            job.update(status="interrupted", stage="interrupted")
            raise
        except Exception as exc:
            job.update(status="partial" if job["completed_windows"] else "failed", stage="failed", error=str(exc)[:500])
            logger.warning("[%s] 总结任务未完成: %s", job["session_id"], exc)
        finally:
            job["finished_at"] = time.time()
            self.reflection._storage_sessions_inflight.discard(job["session_id"])
            await self._persist_state()

    async def scan_idle_once(self):
        """Keyset page scan; each poll reads at most the configured session limit."""
        if self._closing:
            return []
        async with self._scan_lock:
            connection = getattr(self.conversations.store, "connection", None)
            if connection is None:
                return []
            limit = self._option("max_sessions_per_scan", 50, 1, 500)
            async with connection.execute(
                "SELECT id, session_id FROM sessions WHERE id>? "
                "AND json_type(metadata,'$.summary_boundary')='object' ORDER BY id LIMIT ?",
                (self._scan_after_id, limit)) as cursor:
                rows = await cursor.fetchall()
            results = []
            for row in rows:
                if self._closing:
                    break
                # One provider-heavy summary at a time; avoid a queue of LLM calls.
                if self._tasks:
                    break
                self._scan_after_id = int(row["id"])
                await self._persist_state()
                try:
                    result = await self.request_summary(row["session_id"], trigger="idle")
                    if result.get("operation_id"):
                        results.append(result)
                except (ValueError, TypeError):
                    continue
            else:
                if len(rows) < limit:
                    self._scan_after_id = 0
            return results

    async def _idle_loop(self):
        while not self._closing:
            try:
                await self.scan_idle_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("空闲总结扫描失败，将在下次检查重试", exc_info=True)
            await asyncio.sleep(self._option("check_interval_seconds", 60, 10, 3600))
