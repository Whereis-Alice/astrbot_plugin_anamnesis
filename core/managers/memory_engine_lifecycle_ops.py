"""MemoryEngine 重要度衰减、访问统计重试与图谱重建 Mixin。"""

import asyncio
import json
import math
import sqlite3
import time
from typing import Any

import aiosqlite
from astrbot.api import logger

from ...storage.sqlite_utils import configure_sqlite_connection, sqlite_connect_kwargs
from ..utils.number_utils import clamp_float, safe_float
from .memory_mutation import (
    memory_mutation_task,
    serialize_memory_mutation,
    track_memory_write,
)


class MemoryEngineLifecycleOpsMixin:
    """负责重要度更新、每日衰减、访问计数批量重试落盘与图谱回填重建。"""

    @staticmethod
    def _is_sqlite_lock_error(error: BaseException) -> bool:
        """Return whether an exception means SQLite is temporarily busy.

        Different SQLite adapters expose the same condition as either
        ``sqlite3.OperationalError`` or an adapter-specific subclass, so use
        both the type and the stable message text.
        """

        message = str(error).lower()
        # SQLite uses several stable variants, including "database table is
        # locked" and "database schema is locked".  Keep the check narrow
        # enough to avoid retrying unrelated application errors while covering
        # both sqlite3 and adapter-wrapped OperationalError instances.
        if (
            not isinstance(error, sqlite3.OperationalError)
            and "database" not in message
        ):
            return False
        return ("locked" in message or "busy" in message) and "database" in message


    def _access_update_retry_options(self) -> tuple[int, float]:
        """Resolve bounded retry settings for best-effort access updates."""

        config = getattr(self, "config", {}) or {}
        try:
            retries = int(config.get("sqlite_lock_retries", 4))
        except (TypeError, ValueError, OverflowError):
            retries = 4
        retries = max(0, min(10, retries))
        try:
            delay = float(config.get("sqlite_lock_retry_delay_seconds", 0.1))
        except (TypeError, ValueError, OverflowError):
            delay = 0.1
        if not math.isfinite(delay):
            delay = 0.1
        delay = max(0.01, min(2.0, delay))
        return retries, delay


    def _schedule_access_updates(self, ids):
        queue = getattr(self, "_queue_access_updates", None)
        if callable(queue):
            queue(ids)
        else:
            self._create_tracked_task(self._update_access_times_internal(ids))


    @track_memory_write
    async def rebuild_graph_index(self) -> dict[str, int]:
        """Stream active documents into a safe graph-memory rebuild."""
        if self.graph_memory_manager is None:
            return {"rebuilt": 0, "skipped": 0}

        if self.db_connection is None:
            raise RuntimeError("memory database is not initialized")

        async def active_memory_batches():
            last_id = 0
            batch_size = 200
            while True:
                cursor = await self.db_connection.execute(
                    """
                    SELECT id, text, metadata
                    FROM documents
                    WHERE id > ?
                      AND COALESCE(
                          json_extract(metadata, '$.status'), 'active'
                      ) = 'active'
                    ORDER BY id
                    LIMIT ?
                    """,
                    (last_id, batch_size),
                )
                rows = await cursor.fetchall()
                if not rows:
                    break

                batch: list[tuple[int, str, dict[str, Any]]] = []
                for row in rows:
                    metadata = row["metadata"] or {}
                    if isinstance(metadata, str):
                        try:
                            metadata = json.loads(metadata)
                        except (json.JSONDecodeError, TypeError):
                            metadata = {}
                    elif not isinstance(metadata, dict):
                        metadata = {}
                    batch.append((int(row["id"]), str(row["text"] or ""), metadata))

                last_id = int(rows[-1]["id"])
                yield batch

        self._invalidate_search_cache()
        return await self.graph_memory_manager.rebuild_memory_batches(
            active_memory_batches()
        )


    async def update_importance(self, memory_id: int, new_importance: float) -> bool:
        """
        更新记忆重要性

        Args:
            memory_id: 记忆ID
            new_importance: 新重要性值(0-1)

        Returns:
            bool: 是否更新成功
        """
        return await self.update_memory(memory_id, {"importance": new_importance})


    @serialize_memory_mutation
    async def apply_daily_decay(self, decay_rate: float, days: int = 1) -> int:
        """
        批量应用重要性衰减

        Args:
            decay_rate: 每日衰减率 (0-1)
            days: 衰减天数（用于补偿错过的天数）

        Returns:
            int: 受影响的记忆数量；失败返回 -1，调度器应保留重试机会
        """
        if decay_rate <= 0 or days <= 0:
            return 0

        if self.db_connection is None:
            logger.error("[衰减] 数据库连接未初始化")
            return -1

        try:
            if decay_rate >= 1:
                decay_rate = 1.0
            access_window_days = float(
                self.config.get("access_decay_window_days", 30.0)
            )
            max_access_count = float(self.config.get("access_decay_max_count", 10.0))
            access_decay_multiplier = float(
                self.config.get("access_count_decay_multiplier", 0.5)
            )
            protected_threshold = clamp_float(
                self.config.get("protected_importance_threshold"), default=1.0
            )
            access_window_start = time.time() - max(1.0, access_window_days) * 86400.0
            access_decay_multiplier = max(0.0, min(1.0, access_decay_multiplier))
            cursor = await self.db_connection.execute(
                "SELECT id, metadata FROM documents WHERE json_extract(metadata, '$.importance') IS NOT NULL OR metadata LIKE '%\"importance\"%'"
            )
            rows = await cursor.fetchall()

            safe_json_dict = self._safe_json_dict

            def _compute_updates() -> list[tuple[float, int]]:
                updates: list[tuple[float, int]] = []
                for row in rows:
                    metadata = safe_json_dict(row["metadata"])
                    importance = clamp_float(metadata.get("importance"), default=0.5)
                    if importance >= protected_threshold:
                        continue
                    access_count = safe_float(metadata.get("access_count"), 0.0)
                    last_access_time = safe_float(
                        metadata.get("last_access_time"), 0.0
                    )

                    recent_access_factor = (
                        1.0 if last_access_time >= access_window_start else 0.5
                    )
                    access_factor = min(1.0, access_count / max(1.0, max_access_count))
                    effective_decay_rate = decay_rate * (
                        1 - 0.5 * access_factor * recent_access_factor
                    )
                    decay_factor = (1 - effective_decay_rate) ** days
                    updates.append((decay_factor, int(row["id"])))
                return updates

            # 卸载逐行 JSON 解析与数值计算，避免阻塞事件循环。
            updates = await asyncio.to_thread(_compute_updates)

            if not updates:
                return 0

            sql = """
                UPDATE documents
                SET metadata = json_set(
                    metadata,
                    '$.importance', MAX(0.01, ROUND(
                        MIN(1.0, MAX(0.0, anam_finite_number(
                            json_extract(metadata, '$.importance'), 0.5
                        ))) * ?, 4
                    )),
                    '$.access_count', CAST(
                        anam_finite_number(json_extract(metadata, '$.access_count'), 0)
                        * ? AS INTEGER
                    )
                )
                WHERE id = ? AND json_valid(metadata)
                  AND MIN(1.0, MAX(0.0, anam_finite_number(
                      json_extract(metadata, '$.importance'), 0.5
                  ))) < ?
                """
            parameters = [
                (factor, access_decay_multiplier, doc_id, protected_threshold)
                for factor, doc_id in updates
            ]

            async def write_decay(connection):
                await connection.create_function(
                    "anam_finite_number", 2, safe_float, deterministic=True
                )
                await connection.execute("SAVEPOINT anam_daily_decay")
                try:
                    cursor = await connection.executemany(sql, parameters)
                    await connection.execute("RELEASE SAVEPOINT anam_daily_decay")
                    return cursor.rowcount
                except BaseException:
                    # 本批次任一步失败都撤销衰减，避免重试时前半批被重复衰减。
                    await connection.execute("ROLLBACK TO SAVEPOINT anam_daily_decay")
                    await connection.execute("RELEASE SAVEPOINT anam_daily_decay")
                    raise

            async def finish_decay(connection):
                # aiosqlite 入队的提交不会随 await 取消而撤销。保护事务收尾，
                # 让调用方拿到确定结果，避免取消打断 RELEASE 后错误地重试。
                transaction = asyncio.create_task(write_decay(connection))
                try:
                    return await asyncio.shield(transaction)
                except asyncio.CancelledError:
                    while not transaction.done():
                        try:
                            await asyncio.shield(transaction)
                        except asyncio.CancelledError:
                            continue
                        except Exception:
                            break
                    # 取回事务异常，但取消仍应传播。
                    if not transaction.cancelled():
                        error = transaction.exception()
                        if error is None:
                            self._invalidate_search_cache()
                    raise

            db_path = getattr(self, "db_path", None)
            if db_path:
                # 与多步记忆写入隔离，衰减不会提交/回滚主连接上的其它工作。
                async with aiosqlite.connect(
                    db_path, **sqlite_connect_kwargs(self.config)
                ) as connection:
                    await configure_sqlite_connection(connection, self.config)
                    affected = await finish_decay(connection)
            else:
                affected = await finish_decay(self.db_connection)

            logger.info(
                f"[衰减] 批量衰减完成: 衰减率={decay_rate}, 天数={days}, "
                f"访问窗口={access_window_days:.1f}天, 影响记录={affected}"
            )

            self._invalidate_search_cache()
            return affected

        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"[衰减] 批量衰减失败: {e}", exc_info=True)
            return -1


    async def update_access_time(self, memory_id: int) -> bool:
        """
        更新最后访问时间

        Args:
            memory_id: 记忆ID

        Returns:
            bool: 是否更新成功
        """
        return await self._update_access_time_internal(memory_id)


    async def _update_access_time_internal(self, memory_id: int) -> bool:
        """Atomically bump a single memory's access time and count."""
        return await self._update_access_times_internal([memory_id])


    async def _update_access_times_internal(self, doc_ids: list[int], *, counts=None) -> bool:
        """Atomically bump access time and count for multiple memories in one UPDATE.

        Args:
            doc_ids: Document ids to update.

        Returns:
            bool: True if at least one row was updated.
        """
        unique_ids = list(dict.fromkeys(int(doc_id) for doc_id in doc_ids))
        if not unique_ids:
            return False

        current_time = time.time()
        retries, retry_delay = self._access_update_retry_options()
        lock = getattr(self, "_access_update_lock", None)
        # Prefer the isolated connection created by MemoryEngine.  Falling
        # back to ``db_connection`` keeps the mixin usable in small test
        # doubles and by older embedders that do not provide one.
        access_connection = getattr(self, "_access_update_connection", None)
        if access_connection is None:
            access_connection = getattr(self, "db_connection", None)

        async def _write_once() -> bool:
            if access_connection is None:
                return False

            # 单条原子 SQL，避免并发召回任务对同一记忆产生丢失更新，
            # 同时将多条结果合并为一次 commit 以降低写放大。
            placeholders = ",".join("?" * len(unique_ids))
            increments = "CASE id " + " ".join("WHEN ? THEN ?" for _ in unique_ids) + " ELSE 1 END"
            count_params = [value for doc_id in unique_ids
                            for value in (doc_id, max(1, int((counts or {}).get(doc_id, 1))))]
            cursor = await access_connection.execute(
                f"""
                UPDATE documents
                SET metadata = CASE
                    WHEN json_valid(metadata) THEN json_set(
                        json_set(metadata, '$.last_access_time', ?),
                        '$.access_count',
                        MIN(
                            COALESCE(
                                CAST(json_extract(metadata, '$.access_count') AS INTEGER),
                                0
                            ) + ({increments}),
                            1000000
                        )
                    )
                    ELSE json_set('{{}}', '$.last_access_time', ?, '$.access_count', ({increments}))
                END
                WHERE id IN ({placeholders})
                """,
                (current_time, *count_params, current_time, *count_params, *unique_ids),
            )
            await access_connection.commit()
            return cursor.rowcount > 0

        for attempt in range(retries + 1):
            try:
                # The engine's access-update lock coalesces the burst of
                # best-effort recall writes.  Keep compatibility with small
                # test doubles that do not define the lock.
                if lock is None:
                    return await _write_once()
                async with lock:
                    return await _write_once()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                # A failed UPDATE may leave a pending transaction on the
                # aiosqlite connection.  Roll it back before retrying so the
                # next attempt does not inherit a stale write lock.
                if access_connection is not None:
                    try:
                        await access_connection.rollback()
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.debug(
                            "访问时间更新失败后的事务回滚失败",
                            exc_info=True,
                        )

                if not self._is_sqlite_lock_error(error) or attempt >= retries:
                    # 访问时间是增强性元数据，失败不应影响召回主流程。
                    logger.warning(
                        f"批量更新访问时间失败 (doc_ids={unique_ids}): {error}",
                        exc_info=True,
                    )
                    return False

                wait_seconds = min(2.0, retry_delay * (2**attempt))
                logger.debug(
                    "SQLite 暂时繁忙，稍后重试访问时间更新 "
                    f"(attempt={attempt + 1}/{retries}, wait={wait_seconds:.2f}s, "
                    f"doc_ids={unique_ids})"
                )
                await asyncio.sleep(wait_seconds)

        return False

