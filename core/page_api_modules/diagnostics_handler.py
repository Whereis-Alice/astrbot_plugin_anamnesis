"""Read-only administrator diagnostics for Anamnesis Pages."""

from __future__ import annotations

import math
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite
from astrbot.api import logger

from ..memory_groups import MEMORY_GROUP_SQL, parse_group_key
from .utils import PageApiUtils


@asynccontextmanager
async def _reader(engine):
    """Read committed data without holding up writes on the engine connection."""
    path = getattr(engine, "db_path", None)
    if not path or path == ":memory:":
        yield engine.db_connection
        return
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    async with aiosqlite.connect(uri, uri=True) as db:
        yield db


# Aggregate by provenance, even with global or per-user memory storage.
# Keep imported legacy channels separately when no group source is known.
_CHANNELS = f"""
    WITH origins AS (
        SELECT id, COALESCE({MEMORY_GROUP_SQL},
            CASE WHEN json_extract(metadata, '$.session_id') GLOB 'livingmemory:channel:?*:?*'
                 THEN json_extract(metadata, '$.session_id') END) AS origin,
            CASE WHEN json_type(metadata, '$.source_group_name') = 'text'
                 THEN NULLIF(TRIM(json_extract(metadata, '$.source_group_name')), '') END AS name,
            CAST(json_extract(metadata, '$.create_time') AS REAL) AS written
        FROM documents
        WHERE CASE WHEN json_valid(metadata)
              THEN COALESCE(json_extract(metadata, '$.status'), 'active') = 'active' END
    ), grouped AS (
        SELECT origin, COUNT(*) AS n, MAX(written) AS latest,
               MAX(CASE WHEN name IS NOT NULL THEN id END) AS named_id
        FROM origins GROUP BY origin HAVING origin IS NOT NULL
    ), filtered AS (
        SELECT origin, n, latest, TRIM(json_extract(d.metadata, '$.source_group_name')) AS label
        FROM grouped LEFT JOIN documents d ON d.id = grouped.named_id
        WHERE ? = '' OR INSTR(LOWER(origin), ?) > 0 OR INSTR(LOWER(label), ?) > 0
    ), page AS (
        SELECT * FROM filtered ORDER BY latest DESC, n DESC, origin LIMIT ? OFFSET ?
    )
    SELECT origin, n, latest, label, total
    FROM (SELECT COUNT(*) AS total FROM filtered) LEFT JOIN page ON 1
    ORDER BY latest DESC, n DESC, origin
"""


def _id(value: Any) -> int | None:
    if (
        type(value) is str
        and len(value) <= 19
        and value.isascii()
        and value.isdecimal()
    ):
        value = int(value)
    return value if type(value) is int and 0 < value < 2**63 else None


def _ids(value: Any) -> list[int]:
    if not isinstance(value, list):
        return []
    return [item for raw in value[:200] if (item := _id(raw)) is not None]


class DiagnosticsHandler:
    def __init__(self, utils: PageApiUtils) -> None:
        self.utils = utils

    def usage(self, processor: Any) -> dict[str, Any]:
        metrics = getattr(processor, "usage_metrics", None)
        if metrics is None:
            return self.utils.error("记忆处理器尚未就绪")
        return self.utils.ok(
            {
                "usage": metrics.snapshot(),
                "timeout_seconds": processor.llm_call_timeout_seconds or None,
                "fallback_provider_ids": list(processor.llm_fallback_provider_ids),
            }
        )

    def audit(self, service: Any, limit: Any) -> dict[str, Any]:
        try:
            limit = max(1, min(200, int(limit)))
        except (TypeError, ValueError):
            return self.utils.error("limit 必须是整数")
        records = service.recent_audit(limit) if service is not None else []
        return self.utils.ok({"records": records, "total": len(records)})

    async def channels(self, engine: Any, args: Any) -> dict[str, Any]:
        """Count only active documents, using the same source keys as the memory page."""
        try:
            limit = max(1, min(200, int(args.get("limit", 100))))
            offset = max(0, min(2**63 - 1, int(args.get("offset", 0))))
        except (TypeError, ValueError):
            return self.utils.error("limit 和 offset 必须是整数")
        query = str(args.get("q", ""))[:200].strip().lower()
        try:
            async with (
                _reader(engine) as db,
                db.execute(_CHANNELS, (query, query, query, limit, offset)) as cur,
            ):
                rows = await cur.fetchall()
        except (
            sqlite3.Error,
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            AttributeError,
        ):
            logger.exception("读取群聊记忆统计失败")
            return self.utils.error("读取群聊记忆统计失败")
        channels = []
        total = int(rows[0][4]) if rows else 0
        for scope, count, latest, name, _ in rows:
            if not scope:
                continue
            group = parse_group_key(scope)
            if group:
                platform, channel_id = group
            else:
                platform, _, channel_id = scope.removeprefix(
                    "livingmemory:channel:"
                ).partition(":")
            channels.append(
                {
                    "scope": scope,
                    "group": scope if group else None,
                    "platform": platform,
                    "channel_id": channel_id,
                    "group_name": name,
                    "memory_count": count,
                    "latest_create_time": latest
                    if latest and math.isfinite(latest)
                    else None,
                }
            )
        return self.utils.ok(
            {
                "channels": channels,
                "total": total,
                "has_more": offset + len(channels) < total,
            }
        )

    async def _relationships(self, db: Any, target: int, metadata: dict) -> dict:
        """Bound legacy replacement traversal. Do not follow cycles or malformed IDs."""
        current = target
        meta = metadata
        seen = {target}
        chain = []
        for _ in range(5):
            next_id = _id(meta.get("superseded_by"))
            if next_id is None or next_id in seen:
                break
            chain.append({"id": current, "superseded_by": next_id})
            seen.add(next_id)
            async with db.execute(
                "SELECT metadata FROM documents WHERE id=?", (next_id,)
            ) as cur:
                row = await cur.fetchone()
            current = next_id
            if not row:
                break
            meta = self.utils.normalize_metadata(row[0])
        if chain:
            chain.append({"id": current})
        async with db.execute(
            """SELECT id FROM documents WHERE
               CASE WHEN json_valid(metadata) THEN json_extract(metadata, '$.superseded_by') END = ?
               ORDER BY id DESC LIMIT 20""",
            (target,),
        ) as cur:
            previous = [{"id": row[0]} for row in await cur.fetchall()]
        return {
            "chain": chain,
            "superseded_by": _id(metadata.get("superseded_by")),
            "superseded_at": metadata.get("superseded_at"),
            "of": previous,
        }

    async def lineage(self, engine: Any, recall: Any, raw_id: Any) -> dict[str, Any]:
        """Project source, graph and recent hits without dumping all stored metadata."""
        target = _id(raw_id)
        if not target:
            return self.utils.error("memory_id 必须是正整数")
        try:
            async with _reader(engine) as db:
                async with db.execute(
                    "SELECT text, metadata FROM documents WHERE id=?", (target,)
                ) as cur:
                    row = await cur.fetchone()
                if not row:
                    return self.utils.error("记忆不存在")
                text, raw_metadata = row
                meta = self.utils.normalize_metadata(raw_metadata)
                relationships = await self._relationships(db, target, meta)
        except (
            sqlite3.Error,
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            AttributeError,
        ):
            logger.exception("读取记忆关联失败")
            return self.utils.error("读取记忆关联失败")

        messages = []
        try:
            get_source = getattr(engine, "get_memory_source", None)
            if callable(get_source):
                messages = await get_source(target) or []
        except Exception:  # noqa: BLE001 - a failed optional projection must not hide lineage.
            logger.warning("记忆来源暂时不可用")
        graph = None
        graph_store = self.utils.get_graph_store(engine)
        if graph_store is not None:
            try:
                graph = await graph_store.get_subgraph_for_memories(
                    [target], limit_entries=36, limit_nodes=48, limit_edges=72
                )
            except Exception:  # noqa: BLE001 - a failed optional projection must not hide lineage.
                logger.warning("记忆关联图谱暂时不可用")
        traces = []
        runtime = getattr(recall, "_recall_runtime", None)
        if runtime is not None:
            try:
                traces = runtime.citing_traces(target)
            except Exception:  # noqa: BLE001 - a failed optional projection must not hide lineage.
                logger.warning("记忆召回追踪暂时不可用")
        return self.utils.ok(
            {
                "memory_id": target,
                "memory": {
                    "id": target,
                    "text": text,
                    "summary": meta.get("persona_summary")
                    or meta.get("canonical_summary")
                    or text,
                    "create_time": meta.get("create_time"),
                    "status": meta.get("status") or "active",
                    "importance": meta.get("importance"),
                    "session_id": meta.get("session_id"),
                },
                "sources": {
                    "count": len(messages),
                    "messages": messages,
                    "source_window": meta.get("source_window"),
                    "source_windows": meta.get("source_windows") or [],
                    "source_message_count": meta.get("source_message_count"),
                    "has_source": bool(messages or meta.get("has_source")),
                },
                "supersedes": relationships,
                "links": {
                    "previous_id": _id(meta.get("previous_id")),
                    "parent_memory_id": _id(meta.get("parent_memory_id")),
                    "related_ids": _ids(meta.get("related_ids")),
                    "consolidated_from": _ids(meta.get("consolidated_from")),
                },
                "graph": graph,
                "traces": traces,
            }
        )
