"""MemoryEngine 原文溯源与导入/导出传输操作 Mixin。"""

import asyncio
import json
import sqlite3
import time
from typing import Any

import aiosqlite

from ...storage.sqlite_utils import configure_sqlite_connection, sqlite_connect_kwargs
from ..memory_groups import MEMORY_GROUP_SQL
from ..memory_transfer import MAX_IMPORT_ENTRIES, memory_import_key
from ..utils.number_utils import clamp_float
from .memory_mutation import serialize_memory_mutation


class MemoryEngineTransferMixin:
    """负责记忆原文存储、批量导出投影与导入去重键查询。"""

    @serialize_memory_mutation
    async def save_memory_source(
        self, memory_id: int, source_messages: list[dict[str, Any]]
    ) -> None:
        """Persist source messages outside retrieval metadata and indexes."""
        if self.db_connection is None:
            raise RuntimeError("数据库连接未初始化")
        async with self.db_connection.execute("SELECT 1 FROM documents WHERE id=?", (int(memory_id),)) as cursor:
            if await cursor.fetchone() is None:
                raise RuntimeError("记忆已删除，无法保存原文")
        now = time.time()
        await self.db_connection.execute(
            """
            INSERT INTO memory_sources(memory_id, source_json, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(memory_id) DO UPDATE SET
                source_json = excluded.source_json,
                updated_at = excluded.updated_at
            """,
            (
                int(memory_id),
                json.dumps(source_messages, ensure_ascii=False),
                now,
                now,
            ),
        )
        await self.db_connection.commit()


    async def get_memory_source(self, memory_id: int) -> list[dict[str, Any]]:
        """Return structured source messages for one memory."""
        if self.db_connection is None:
            return []
        cursor = await self.db_connection.execute(
            "SELECT source_json FROM memory_sources WHERE memory_id = ?",
            (int(memory_id),),
        )
        row = await cursor.fetchone()
        if not row:
            return []
        try:
            value = json.loads(row[0])
        except (json.JSONDecodeError, TypeError):
            return []
        return value if isinstance(value, list) else []


    async def get_memory_transfer_records(
        self, memory_ids: list[int] | None = None, *, group: str | None = None
    ) -> list[dict[str, Any]]:
        """Return portable memory records without retrieval-index internals."""
        if memory_ids is not None and group is not None:
            raise ValueError("请选择按群导出或导出指定的记忆 ID")
        if self.db_connection is None:
            return []

        normalized_ids: list[int] | None = None
        if memory_ids is not None:
            normalized_ids = list(dict.fromkeys(int(item) for item in memory_ids))
            if not normalized_ids:
                return []

        async def _fetch_rows(connection, batch: list[int] | None):
            params: list[Any] = []
            where_clause = ""
            if batch is not None:
                placeholders = ",".join("?" * len(batch))
                where_clause = f"WHERE d.id IN ({placeholders})"
                params.extend(batch)
            cursor = await connection.execute(
                f"""
            SELECT d.id, d.text, d.metadata, d.created_at, d.updated_at,
                   s.source_json
            FROM documents AS d
            LEFT JOIN memory_sources AS s ON s.memory_id = d.id
            {where_clause}
            ORDER BY d.id ASC
            """,
                params,
            )
            return await cursor.fetchall()

        atoms_by_parent = {}
        # Documents, retained source and lifecycle rows must come from one
        # snapshot. A separate read connection also leaves the engine's shared
        # write transaction untouched while export is running.
        async with aiosqlite.connect(
            self.db_path, **sqlite_connect_kwargs(self.config),
        ) as connection:
            await configure_sqlite_connection(connection, self.config)
            connection.row_factory = aiosqlite.Row
            await connection.execute("PRAGMA query_only=ON")
            await connection.execute("BEGIN")
            try:
                if group is not None:
                    async with connection.execute(
                        f"SELECT id FROM documents WHERE {MEMORY_GROUP_SQL} = ? "
                        "ORDER BY id LIMIT ?",
                        (group, MAX_IMPORT_ENTRIES + 1),
                    ) as cursor:
                        group_ids = await cursor.fetchall()
                    if len(group_ids) > MAX_IMPORT_ENTRIES:
                        raise ValueError(
                            f"单次最多导出 {MAX_IMPORT_ENTRIES} 条记忆，请选择部分记忆"
                        )
                    normalized_ids = [row["id"] for row in group_ids]

                if normalized_ids is None:
                    rows = await _fetch_rows(connection, None)
                else:
                    rows = []
                    for offset in range(0, len(normalized_ids), 500):
                        rows.extend(await _fetch_rows(
                            connection, normalized_ids[offset:offset+500],
                        ))
                    rows.sort(key=lambda row: int(row["id"]))
                cursor = await connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_atoms'",
                )
                has_atoms = await cursor.fetchone() is not None
                if has_atoms:
                    ids = [int(row["id"]) for row in rows]
                    for offset in range(0, len(ids), 500):
                        batch = ids[offset:offset+500]
                        cursor = await connection.execute(
                            "SELECT * FROM memory_atoms WHERE parent_memory_id IN "
                            f"({','.join('?' for _ in batch)}) ORDER BY id", batch,
                        )
                        for atom in await cursor.fetchall():
                            atoms_by_parent.setdefault(int(atom["parent_memory_id"]), []).append(dict(atom))
            finally:
                await connection.rollback()
        records: list[dict[str, Any]] = []

        def _build_records() -> list[dict[str, Any]]:
            # 逐行 JSON 解析属于 CPU 密集工作，整体在 to_thread 中执行
            for row in rows:
                metadata = self._safe_json_dict(row["metadata"])
                source_messages: list[dict[str, Any]] = []
                if row["source_json"]:
                    try:
                        parsed_source = json.loads(row["source_json"])
                    except (json.JSONDecodeError, TypeError):
                        parsed_source = []
                    if isinstance(parsed_source, list):
                        source_messages = parsed_source
                record = {
                    "original_id": int(row["id"]),
                    "content": str(row["text"] or ""),
                    "importance": clamp_float(
                        metadata.get("importance"), default=0.5
                    ),
                    "session_id": metadata.get("session_id"),
                    "persona_id": metadata.get("persona_id"),
                    "metadata": metadata,
                    "source_messages": source_messages,
                    "storage_created_at": row["created_at"],
                    "storage_updated_at": row["updated_at"],
                }
                if has_atoms:
                    record["atoms"] = atoms_by_parent.get(int(row["id"]), [])
                records.append(record)
            return records

        await asyncio.to_thread(_build_records)
        return records


    async def get_memory_import_keys(self) -> set[tuple[str, str, str]]:
        """Return duplicate keys for existing memories."""
        if self.db_connection is None:
            return set()
        # 只取去重键所需的列，避免把整份 metadata 拉进内存
        cursor = await self.db_connection.execute(
            "SELECT text, "
            "CASE WHEN json_valid(metadata) "
            "THEN json_extract(metadata, '$.session_id') END AS session_id, "
            "CASE WHEN json_valid(metadata) "
            "THEN json_extract(metadata, '$.persona_id') END AS persona_id "
            "FROM documents"
        )
        rows = await cursor.fetchall()

        def _compute_keys() -> set[tuple[str, str, str]]:
            return {
                memory_import_key(
                    str(row["text"] or ""),
                    row["session_id"],
                    row["persona_id"],
                )
                for row in rows
            }

        return await asyncio.to_thread(_compute_keys)


    async def has_memory_import_key(
        self, key: tuple[str, str, str], *, exclude_memory_id: int | None = None
    ) -> bool:
        """Check current scoped documents; callers guard the check and write together."""
        if self.db_connection is None:
            return False

        def scope_values(value: str) -> list[Any]:
            # Match memory_import_key's None/empty/zero equivalence and legacy
            # JSON numeric scopes while keeping expression indexes usable.
            if not value:
                return [None, "", 0]
            values: list[Any] = [value]
            for converter in (int, float):
                try:
                    number = converter(value)
                except (ValueError, OverflowError):
                    continue
                if str(number) == value and number not in values:
                    values.append(number)
            return values

        scopes = [scope_values(key[1]), scope_values(key[2])]

        async def query(*, safe_json: bool):
            expressions = [
                f"json_extract(metadata, '$.{field}')"
                for field in ("session_id", "persona_id")
            ]
            if safe_json:
                expressions = [
                    f"CASE WHEN json_valid(metadata) THEN {expr} END"
                    for expr in expressions
                ]
            conditions = [
                "(" + " OR ".join(f"{expr} IS ?" for _ in values) + ")"
                for expr, values in zip(expressions, scopes)
            ]
            async with self.db_connection.execute(
                f"SELECT id,text, {expressions[0]} AS session_id, "
                f"{expressions[1]} AS persona_id, "
                "CASE WHEN json_valid(metadata) THEN json_extract(metadata,'$.status') END AS status "
                "FROM documents WHERE " + " AND ".join(conditions)
                + (" AND id != ?" if exclude_memory_id is not None else ""),
                [value for values in scopes for value in values]
                + ([exclude_memory_id] if exclude_memory_id is not None else []),
            ) as cursor:
                return await cursor.fetchall()

        try:
            rows = await query(safe_json=False)
        except sqlite3.OperationalError as exc:
            if "malformed json" not in str(exc).lower():
                raise
            rows = await query(safe_json=True)
        matches = await asyncio.to_thread(
            lambda: [row for row in rows if
                memory_import_key(row["text"], row["session_id"], row["persona_id"]) == key]
        )
        if any(row["status"] != "importing" for row in matches):
            return True
        if matches:
            ids = [row["id"] for row in matches]
            raise ValueError(f"同范围内存在未完成的导入暂存记忆 {ids}，请重试原任务或核验后清理")
        return False

