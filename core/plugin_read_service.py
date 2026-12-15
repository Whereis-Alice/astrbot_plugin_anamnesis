"""Revocable exact-origin grants for the optional host service registry."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import time
from collections import deque
from pathlib import Path
from types import SimpleNamespace

from .managers.memory_mutation import memory_mutation_guard, settle_memory_mutation_task
from .memory_scope import is_event_memory_allowed, resolve_memory_scope
from .passive_group_capture import is_plugin_enabled_for_session, is_session_enabled
from .recall_persona import persona_matches
from .retrieval.hybrid_retriever import HybridResult
from .utils import get_persona_id


class PluginReadService:
    """No grants by default. Tokens are returned once; only hashes reach disk."""

    def __init__(self, plugin):
        self.plugin = plugin
        self.path = Path(plugin._data_dir) / "plugin_read_grants.json"
        self._grants: dict[str, dict] | None = None
        self._lock = asyncio.Lock()
        self._reads: set[asyncio.Task] = set()
        self._admissions = 0
        self._rate = {}
        self.registered = False
        self._closing = False
        self._audit: deque[dict] = deque(maxlen=200)

    def _record_action(self, action: str, identifier: str | None, status: str = "ok") -> None:
        # Only internal grant IDs are passed in. Do not record user-supplied tokens,
        # queries, origins, labels, error strings or recalled text.
        self._audit.appendleft({
            "action": action, "grant_id": identifier, "status": status, "created_at": time.time()
        })

    def recent_audit(self, limit: int = 50) -> list[dict]:
        """Return a copy of the newest bounded audit rows for the admin page."""
        return [row.copy() for row in list(self._audit)[:limit]]

    @staticmethod
    def _valid_origin(origin):
        return (isinstance(origin, str) and 2 <= origin.count(":") <= 10
            and len(origin) <= 512 and origin == origin.strip()
            and not any(ord(char) < 32 or char in "*?" for char in origin))

    @classmethod
    def _valid_record(cls, identifier, record):
        if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{24}", identifier):
            return False
        if not isinstance(record, dict) or set(record) != {
            "id", "label", "origin", "persona_id", "background",
            "created_at", "expires_at", "token_hash",
        }:
            return False
        created_at, expires_at = record.get("created_at"), record.get("expires_at")
        return (
            record.get("id") == identifier
            and isinstance(record.get("label"), str) and len(record["label"]) <= 100
            and cls._valid_origin(record.get("origin"))
            and isinstance(record.get("persona_id"), str)
            and bool(record["persona_id"].strip())
            and len(record["persona_id"]) <= 200
            and record["persona_id"] != "[%None]"
            and type(record.get("background")) is bool
            and type(created_at) in (int, float) and math.isfinite(created_at)
            and type(expires_at) in (int, float) and math.isfinite(expires_at)
            and created_at <= expires_at <= created_at + 366 * 86400
            and isinstance(record.get("token_hash"), str)
            and re.fullmatch(r"[0-9a-f]{64}", record["token_hash"]) is not None
        )

    async def _load(self):
        if self._grants is not None:
            return
        try:
            saved = json.loads(await asyncio.to_thread(self.path.read_text, encoding="utf-8"))
            if not isinstance(saved, dict) or len(saved) > 100:
                raise ValueError("invalid grant store")
            if any(not self._valid_record(identifier, row) for identifier, row in saved.items()):
                raise ValueError("invalid grant store")
            self._grants = saved
        except FileNotFoundError:
            self._grants = {}
        # Other corruption fails closed and remains visible to the administrator.

    async def _save(self, grants):
        encoded = json.dumps(grants, ensure_ascii=False)
        def write():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name(f"{self.path.name}.{secrets.token_hex(8)}.tmp")
            try:
                with temp.open("w", encoding="utf-8") as output:
                    output.write(encoded)
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temp, self.path)
            finally:
                temp.unlink(missing_ok=True)
        await asyncio.to_thread(write)

    async def _replace_grants(self, grants):
        """Publish only a committed store; cancellation must settle its thread."""
        write = asyncio.create_task(self._save(grants))
        try:
            await asyncio.shield(write)
        except asyncio.CancelledError:
            await settle_memory_mutation_task(write)
            self._grants = grants
            raise
        self._grants = grants

    def _ready(self):
        return (not self._closing and not self.plugin._terminating
            and self.plugin.initializer.is_initialized
            and self.plugin.config_manager.get("plugin_service.enabled", False))

    async def list_grants(self):
        async with self._lock:
            await self._load()
            await self._prune_expired()
            return [{k: v for k, v in grant.items() if k != "token_hash"} for grant in self._grants.values()]

    async def _prune_expired(self):
        """Drop expired grants and their rate windows while holding ``_lock``."""
        now = time.time()
        grants = {key: value for key, value in self._grants.items()
                  if value["expires_at"] > now}
        self._rate = {key: value for key, value in self._rate.items() if key in grants}
        if len(grants) != len(self._grants):
            await self._replace_grants(grants)

    async def issue(self, origin, persona_id, *, label="", lifetime_days=30, background=False):
        if not self.registered or not self.plugin.config_manager.get("plugin_service.enabled", False):
            raise ValueError("请在 AstrBot 4.30.4+ 开启只读服务并重载插件")
        if not self._valid_origin(origin):
            raise ValueError("授权必须指定完整来源会话 ID")
        if not isinstance(persona_id, str) or not persona_id.strip() or len(persona_id) > 200 or persona_id == "[%None]":
            raise ValueError("授权必须绑定一个明确的人格 ID")
        if type(lifetime_days) is not int or not 1 <= lifetime_days <= 365 or type(background) is not bool:
            raise ValueError("授权有效期应为 1–365 天")
        async with self._lock:
            await self._load()
            await self._prune_expired()
            now = time.time()
            grants = dict(self._grants)
            if len(grants) >= 100:
                raise ValueError("授权数量已达上限，请先撤销旧授权")
            token = secrets.token_urlsafe(32)
            identifier = secrets.token_hex(12)
            record = {"id": identifier, "label": str(label)[:100], "origin": origin,
                "persona_id": persona_id, "background": background, "created_at": now,
                "expires_at": now + lifetime_days * 86400,
                "token_hash": hashlib.sha256(token.encode()).hexdigest()}
            grants[identifier] = record
            await self._replace_grants(grants)
            self._record_action("issue", identifier)
            return {k: v for k, v in record.items() if k != "token_hash"} | {"grant": identifier + "." + token}

    async def revoke(self, identifier):
        async with self._lock:
            await self._load()
            await self._prune_expired()
            grants = dict(self._grants)
            removed = grants.pop(str(identifier), None)
            await self._replace_grants(grants)
            self._rate.pop(str(identifier), None)
            if removed:
                self._record_action("revoke", removed["id"])
        return {"revoked": True}

    async def _authorize(self, token, *, consume=False):
        if not isinstance(token, str) or len(token) > 256 or "." not in token:
            raise PermissionError("需要有效的只读授权")
        identifier, secret = token.split(".", 1)
        async with self._lock:
            await self._load()
            if not self._ready():
                raise RuntimeError("Anamnesis 只读服务尚未就绪")
            await self._prune_expired()
            grant = self._grants.get(identifier, {})
            digest = hashlib.sha256(secret.encode()).hexdigest()
            if not hmac.compare_digest(str(grant.get("token_hash", "")), digest) or grant.get("expires_at", 0) <= time.time():
                raise PermissionError("授权已撤销、过期或无效")
            if consume:
                now = time.monotonic()
                window, count = self._rate.get(identifier, (now, 0))
                if now - window >= 60:
                    window, count = now, 0
                if count >= 30 or self._admissions >= 4:
                    raise PermissionError("只读服务繁忙或已达到每分钟 30 次上限")
                self._rate[identifier] = window, count + 1
                self._admissions += 1
            return dict(grant)

    def _event(self, grant, origin):
        try:
            from astrbot.core.platform.astr_message_event import current_message_event
            event = current_message_event.get()
        except ImportError:
            event = None
        if event is not None and getattr(event, "_execution_active", False):
            if origin not in (None, event.unified_msg_origin) or event.unified_msg_origin != grant["origin"]:
                raise PermissionError("当前会话不在授权范围内")
            return event
        if not grant["background"] or origin != grant["origin"]:
            raise PermissionError("后台调用必须使用明确授权的来源会话")
        # A background job has no authenticated sender and cannot read user-shared scopes.
        if self.plugin.config_manager.get("filtering_settings.memory_scope_mode", "legacy") == "user":
            raise PermissionError("按用户共享的记忆仅允许在实时消息中访问")
        from astrbot.api.platform import MessageSession, MessageType
        session = MessageSession.from_str(origin)
        adapter = self.plugin.context.get_platform_inst(session.platform_id)
        if adapter is None or session.message_type == MessageType.OTHER_MESSAGE:
            raise PermissionError("授权的消息平台不可用")
        return SimpleNamespace(unified_msg_origin=origin,
            get_platform_name=lambda: adapter.meta().name,
            get_sender_id=lambda: "", get_sender_name=lambda: "",
            get_group_id=lambda: session.session_id if session.message_type == MessageType.GROUP_MESSAGE else "")

    async def recent(self, *, grant: str, origin: str | None = None, limit: int = 10):
        return await self._read(None, grant, origin, limit)

    async def search(self, query: str, *, grant: str, origin: str | None = None, limit: int = 5):
        if not isinstance(query, str) or not query.strip() or len(query) > 2000:
            raise ValueError("查询必须为 1–2000 字符")
        return await self._read(query.strip(), grant, origin, limit)

    async def _read(self, query, token, origin, limit):
        if not self._ready():
            raise RuntimeError("Anamnesis 只读服务尚未就绪")
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("limit 应为 1–20 的整数")
        action = "recent" if query is None else "search"
        try:
            grant = await self._authorize(token, consume=True)
        except PermissionError:
            self._record_action(action, None, "denied")
            raise
        task = None
        try:
            event = self._event(grant, origin)
            task = asyncio.create_task(self._read_granted(query, token, grant, event, origin, limit))
            self._reads.add(task)
            result = await asyncio.wait_for(task, timeout=10)
            self._record_action(action, grant["id"])
            return result
        except PermissionError:
            self._record_action(action, grant["id"], "denied")
            raise
        except Exception:
            self._record_action(action, grant["id"], "error")
            raise
        finally:
            if task is not None:
                self._reads.discard(task)
            self._admissions -= 1

    async def _access(self, event, grant):
        origin = event.unified_msg_origin
        if not is_event_memory_allowed(self.plugin.config_manager, event) or not await is_session_enabled(origin) or not await is_plugin_enabled_for_session(origin):
            raise PermissionError("该会话已停用记忆访问")
        persona = await get_persona_id(self.plugin.context, event)
        if not persona or persona != grant["persona_id"]:
            raise PermissionError("当前人格不在授权范围内")
        return resolve_memory_scope(self.plugin.config_manager, event), persona

    @staticmethod
    def _visible(metadata, origin, scope, persona):
        if not isinstance(metadata, dict):
            return False
        return (metadata.get("status", "active") == "active"
            and metadata.get("visibility", "public") == "public"
            and metadata.get("session_id") == scope
            and persona_matches(metadata.get("persona_id"), persona)
            and metadata.get("source_session_id", metadata.get("session_id")) == origin
            and not metadata.get("source_windows") and not metadata.get("consolidated_from"))

    async def _read_granted(self, query, token, grant, event, origin, limit):
        scope, persona = await self._access(event, grant)
        engine = self.plugin.initializer.memory_engine
        if query is None:
            async with engine.db_connection.execute(
                "SELECT id,text,metadata FROM documents WHERE json_valid(metadata) "
                "AND json_extract(metadata,'$.session_id') IS ? "
                "AND json_extract(metadata,'$.persona_id')=? "
                "ORDER BY CAST(json_extract(metadata,'$.create_time') AS REAL) DESC,id DESC LIMIT 200",
                (scope, persona)) as cursor:
                documents = await cursor.fetchall()
            rows = [HybridResult(doc_id=int(row[0]), content=row[1], metadata=json.loads(row[2]),
                bm25_score=0, vector_score=0, final_score=0, rrf_score=0) for row in documents]
        else:
            rows = await engine.hybrid_retriever.search(
                query,
                min(100, limit * 5),
                scope,
                persona,
                source_session_id=event.unified_msg_origin,
                allow_rerank=False,
            )
            rows = engine._filter_by_retrieval_policy(rows)
        rows = [row for row in rows if self._visible(row.metadata, event.unified_msg_origin, scope, persona)]
        # Do not hold a memory lock while an embedding provider is running. At
        # the final boundary, serialize with edits/deletes and re-read current
        # parent/atom contents after all potentially slow host access checks.
        async with memory_mutation_guard(engine):
            current_event = self._event(grant, origin)
            if await self._access(current_event, grant) != (scope, persona):
                raise PermissionError("检索期间会话设置已变化")
            rows = await engine.filter_recall_lifecycle(rows)
            rows = engine._filter_by_retrieval_policy(rows)
            # Revocation, expiry or disablement during any of the reads above
            # takes effect before the result leaves this locked snapshot.
            await self._authorize(token)
            return [{"id": int(row.doc_id), "text": row.content[:4000],
                "score": float(row.final_score) if query is not None else None,
                "metadata": {"create_time": row.metadata.get("create_time"), "importance": row.metadata.get("importance")}}
                for row in rows if self._visible(row.metadata, event.unified_msg_origin, scope, persona)][:limit]

    async def shutdown(self):
        self._closing = True
        tasks = list(self._reads)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
