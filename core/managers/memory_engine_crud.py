"""
MemoryEngine 的核心增删改查 Mixin。
原文传输与衰减/访问统计已分别拆分至 memory_engine_transfer.py 与 memory_engine_lifecycle_ops.py。
"""

import asyncio
import json
import sqlite3
import time
from collections.abc import Awaitable, Callable
from typing import Any

import aiosqlite
from astrbot.api import logger

from ...storage.alias_store import AliasStore
from ...storage.atom_store import AtomStore
from ...storage.sqlite_utils import configure_sqlite_connection, sqlite_connect_kwargs
from ..memory_groups import MEMORY_GROUP_SQL
from ..models.memory_atom import AtomStatus, DecayType
from ..processors.atom_classifier import classify_atoms
from ..retrieval.hybrid_retriever import HybridResult
from ..utils.number_utils import clamp_float, safe_float
from .memory_engine_lifecycle_ops import MemoryEngineLifecycleOpsMixin
from .memory_engine_transfer import MemoryEngineTransferMixin
from .memory_mutation import (
    coordinate_memory_add,
    memory_mutation_task,
    serialize_memory_mutation,
    settle_memory_mutation_task,
    track_memory_write,
)


class MemoryEngineCrudMixin(
    MemoryEngineTransferMixin,
    MemoryEngineLifecycleOpsMixin,
):
    """记忆增删改查；下列注解声明 MemoryEngine 提供的共享状态。"""

    db_connection: aiosqlite.Connection | None


    config: dict[str, Any]


    faiss_db: Any


    atom_enabled: bool


    atom_store: AtomStore | None


    hybrid_retriever: Any | None


    dual_route_retriever: Any | None


    graph_memory_manager: Any | None


    alias_store: AliasStore | None


    _access_update_lock: asyncio.Lock


    _access_update_connection: aiosqlite.Connection | None


    async def _record_participant_aliases(self, metadata: dict[str, Any]) -> None:
        """Persist每个参与者的昵称，失败不影响记忆写入。"""
        alias_store = getattr(self, "alias_store", None)
        if alias_store is None:
            return
        identities = metadata.get("participant_identities")
        if not identities:
            return
        try:
            await alias_store.record_identities(identities)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("[MemoryEngine] 写入昵称别名失败（非致命）", exc_info=True)


    @coordinate_memory_add
    async def add_memory(
        self,
        content: str,
        session_id: str | None = None,
        persona_id: str | None = None,
        importance: float = 0.5,
        metadata: dict[str, Any] | None = None,
        atoms: list | None = None,
        preserve_create_time: bool = False,
        source_messages: list[dict[str, Any]] | None = None,
        preserve_atom_lifecycle: bool = False,
    ) -> int:
        """
        添加新记忆

        Args:
            content: 记忆内容
            session_id: 会话ID(支持多种格式,自动提取UUID)
            persona_id: 人格ID(支持多种格式,自动提取UUID)
            importance: 重要性(0-1)
            metadata: 额外元数据

        Returns:
            int: 记忆ID(doc_id)
        """
        self._assert_writes_open()
        if not content or not content.strip():
            raise ValueError("记忆内容不能为空")

        op_id = await self._start_write_op(
            "add",
            {
                "content_preview": content[:500],
                "session_id": session_id,
                "persona_id": persona_id,
                "importance": importance,
                "metadata": metadata or {},
                "atoms": [
                    self._serialize_atom_for_repair(atom) for atom in (atoms or [])
                ],
            },
        )

        # 准备完整元数据 - 保存完整的 unified_msg_origin，不提取UUID
        # 只在查询/过滤时才提取UUID进行匹配，存储时保留完整信息
        current_time = time.time()
        full_metadata = {
            "session_id": session_id,  # 保存完整的 unified_msg_origin
            "persona_id": persona_id,  # 保存完整的 persona_id
            "importance": max(0.0, min(1.0, importance)),  # 限制在0-1范围
            "create_time": current_time,
            "last_access_time": current_time,
            "status": "active",
        }

        # 合并用户提供的额外元数据
        # 注意：先合并外部metadata，再确保时间字段不被覆盖
        if metadata:
            full_metadata.update(metadata)
        if source_messages:
            full_metadata["has_source"] = True
            full_metadata["source_message_count"] = len(source_messages)
        if atoms:
            full_metadata["atom_types"] = sorted(
                {
                    getattr(getattr(atom, "atom_type", None), "value", "unknown")
                    for atom in atoms
                }
            )

        # 普通新增使用当前时间；物理替换保留原记忆的时间轴位置。
        preserved_create_time = None
        if preserve_create_time and metadata:
            try:
                preserved_create_time = float(metadata.get("create_time"))
            except (TypeError, ValueError):
                preserved_create_time = None
        full_metadata["create_time"] = (
            preserved_create_time
            if preserved_create_time is not None
            else current_time
        )
        full_metadata["last_access_time"] = current_time

        # 记录昵称历史。person 节点只保留最新昵称，别名表负责保存全量改名史。
        await self._record_participant_aliases(full_metadata)

        # 通过混合检索器添加(会同时添加到BM25和向量索引)
        if self.hybrid_retriever is None:
            raise RuntimeError("混合检索器未初始化")
        try:
            doc_id = await self.hybrid_retriever.add_memory(content, full_metadata)
            await self._advance_write_op(
                op_id,
                "document_indexed",
                memory_id=doc_id,
                payload_patch={"memory_id": doc_id},
            )
        except asyncio.CancelledError:
            raise
        except Exception as e:
            await self._advance_write_op(
                op_id,
                "document_failed",
                status="failed",
                error=str(e),
            )
            raise

        # 写入记忆原子
        atom_write_failed = False
        if atoms and self.atom_store is not None and self.atom_enabled:
            prepared_atoms = []
            for atom in atoms:
                atom.session_id = atom.session_id or session_id
                atom.persona_id = atom.persona_id or persona_id
                atom.parent_memory_id = doc_id
                prepared_atoms.append(atom)
            try:
                if preserve_atom_lifecycle:
                    await self.atom_store.insert_many(prepared_atoms, preserve_lifecycle=True)
                else:
                    await self.atom_store.insert_many(prepared_atoms)
                await self._advance_write_op(
                    op_id,
                    "atoms_indexed",
                    memory_id=doc_id,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.error("[MemoryEngine] 批量写入记忆原子失败", exc_info=True)
                failed_atoms: list[dict[str, Any]] = []
                for atom in prepared_atoms:
                    if getattr(atom, "atom_id", 0):
                        continue
                    try:
                        if preserve_atom_lifecycle:
                            await self.atom_store.insert(atom, preserve_lifecycle=True)
                        else:
                            await self.atom_store.insert(atom)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        failed_atoms.append(self._serialize_atom_for_repair(atom))
                        logger.error(
                            f"[MemoryEngine] 写入记忆原子失败: {atom.content[:80]}",
                            exc_info=True,
                        )
                if failed_atoms:
                    await self._advance_write_op(
                        op_id,
                        "atoms_partial",
                        status="needs_repair",
                        memory_id=doc_id,
                        error="atom insert failed",
                        payload_patch={"failed_atoms": failed_atoms},
                    )
                    atom_write_failed = True
                else:
                    await self._advance_write_op(
                        op_id,
                        "atoms_indexed",
                        memory_id=doc_id,
                    )
        else:
            await self._advance_write_op(op_id, "atoms_skipped", memory_id=doc_id)

        needs_repair = atom_write_failed
        if self.graph_memory_manager is not None:
            try:
                await self.graph_memory_manager.index_memory(
                    doc_id, content, full_metadata, atoms
                )
                await self._advance_write_op(
                    op_id,
                    "graph_indexed",
                    status="needs_repair" if needs_repair else "pending",
                    memory_id=doc_id,
                )
            except asyncio.CancelledError:
                raise
            except Exception as e:
                await self._advance_write_op(
                    op_id,
                    "graph_failed",
                    status="needs_repair",
                    memory_id=doc_id,
                    error=str(e),
                )
                needs_repair = True
                logger.error(
                    f"[MemoryEngine] 图记忆索引失败，已标记待修复 (memory_id={doc_id})",
                    exc_info=True,
                )
        else:
            await self._advance_write_op(
                op_id,
                "graph_skipped",
                status="needs_repair" if needs_repair else "pending",
                memory_id=doc_id,
            )

        if source_messages:
            try:
                await self.save_memory_source(doc_id, source_messages)
            except asyncio.CancelledError:
                await asyncio.shield(memory_mutation_task(self, self.delete_memory(doc_id)))
                await asyncio.shield(
                    self._advance_write_op(
                        op_id,
                        "source_failed",
                        status="failed",
                        memory_id=doc_id,
                        error="source write cancelled",
                    )
                )
                raise
            except Exception as exc:
                await self._advance_write_op(
                    op_id,
                    "source_failed",
                    status="failed",
                    memory_id=doc_id,
                    error=str(exc),
                )
                if not await self.delete_memory(doc_id):
                    logger.error(
                        f"[MemoryEngine] 原文写入失败且记忆回滚失败 (memory_id={doc_id})"
                    )
                raise
        if not needs_repair:
            await self._advance_write_op(
                op_id,
                "completed",
                status="completed",
                memory_id=doc_id,
            )
        self._invalidate_search_cache()
        return doc_id


    async def search_memories(
        self,
        query: str,
        k: int = 5,
        session_id: str | None = None,
        persona_id: str | None = None,
        *,
        timeout: float | None = None,
    ) -> list[HybridResult]:
        """
        检索相关记忆

        Args:
            query: 查询字符串
            k: 返回数量
            session_id: 会话ID过滤(可选,应传入unified_msg_origin完整格式)
            persona_id: 人格ID过滤(可选)
            timeout: 检索超时秒数(可选)。None 或 <= 0 表示不限时(默认，行为与旧版本
                完全一致)；设置正值时超时会取消内层检索并抛出 asyncio.TimeoutError，
                由调用方决定降级策略。

        Returns:
            List[HybridResult]: 检索结果列表

        Raises:
            asyncio.TimeoutError: 指定了正的 timeout 且检索超时
        """
        # 空查询短路必须发生在超时包装之前：没有实际检索，不需要计时
        if not query or not query.strip():
            return []

        if timeout is None or timeout <= 0:
            return await self._search_memories_impl(query, k, session_id, persona_id)

        try:
            # wait_for 超时时会取消内层协程并等待其收尾，不会遗留半完成的后台任务
            return await asyncio.wait_for(
                self._search_memories_impl(query, k, session_id, persona_id),
                timeout=timeout,
            )
        except (asyncio.TimeoutError, TimeoutError):
            logger.warning(
                f"记忆检索超过 {timeout}s 超时，已取消本次检索 (k={k}, "
                f"session_id={session_id})"
            )
            raise


    async def _search_memories_impl(
        self,
        query: str,
        k: int,
        session_id: str | None,
        persona_id: str | None,
    ) -> list[HybridResult]:
        """search_memories 的实际检索逻辑（不含超时包装）"""
        cache_key = self._search_cache_key(query, k, session_id, persona_id)
        cached_results = self._get_cached_search_results(cache_key)
        if cached_results is not None:
            lifecycle_filter = getattr(self, "filter_recall_lifecycle", None)
            if callable(lifecycle_filter):
                cached_results = await lifecycle_filter(cached_results)
            cached_results = self._filter_by_retrieval_policy(cached_results)
            self._schedule_access_updates([result.doc_id for result in cached_results])
            return cached_results

        # 如果session_id是unified_msg_origin格式，自动触发旧数据迁移
        if (
            session_id
            and ":" in session_id
            and not session_id.startswith("livingmemory:")
        ):
            # 异步触发迁移，不阻塞查询
            self._create_tracked_task(self._migrate_session_data_if_needed(session_id))

        # 【关键修改】不再提取UUID，直接使用完整的unified_msg_origin进行匹配
        # 因为现在数据库中存储的就是完整格式
        # session_id 和 persona_id 保持原样传递给检索器

        # 执行混合检索 / 双路检索
        if self.dual_route_retriever is not None:
            results = await self.dual_route_retriever.search(
                query,
                k,
                session_id,
                persona_id,
            )
        else:
            if self.hybrid_retriever is None:
                raise RuntimeError("混合检索器未初始化")
            results = await self.hybrid_retriever.search(
                query, k, session_id, persona_id
            )

        results = self._filter_by_retrieval_policy(results)
        atom_merge = getattr(self, "merge_atom_recall_candidates", None)
        if callable(atom_merge):
            results = await atom_merge(query, results, k, session_id, persona_id)
            results = self._filter_by_retrieval_policy(results)
        lifecycle_filter = getattr(self, "filter_recall_lifecycle", None)
        if callable(lifecycle_filter):
            results = await lifecycle_filter(results)
        results = await self._merge_recent_memories(
            results,
            k,
            session_id,
            persona_id,
        )
        if callable(lifecycle_filter):
            results = await lifecycle_filter(results)

        results = self._filter_by_retrieval_policy(results)
        # 异步更新访问时间(不阻塞返回)
        if results:
            self._schedule_access_updates([r.doc_id for r in results])

        self._set_cached_search_results(cache_key, results)
        return results


    async def get_memory(self, memory_id: int) -> dict[str, Any] | None:
        """
        根据ID获取记忆

        Args:
            memory_id: 记忆ID

        Returns:
            Optional[Dict]: 记忆数据,包含text和metadata
        """
        # 从faiss_db的document_storage获取文档
        try:
            # 使用 get_documents (复数) 并传入 ids 参数
            docs = await self.faiss_db.document_storage.get_documents(
                metadata_filters={}, ids=[memory_id], limit=1
            )

            if not docs or len(docs) == 0:
                return None

            doc = docs[0]
            return {
                "id": doc["id"],
                "text": doc["text"],
                "metadata": doc["metadata"],
            }
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("[MemoryEngine] 获取记忆详情失败", exc_info=True)
            return None


    @serialize_memory_mutation
    async def update_memory(
        self,
        memory_id: int,
        updates: dict[str, Any],
    ) -> bool:
        """
        更新记忆（确保多数据库同步）

        支持更新内容、重要性、元数据等。采用不同策略：
        - 内容更新：先创建后删除（避免数据丢失）+ 全库同步
        - 元数据更新：三库同步更新

        Args:
            memory_id: 记忆ID
            updates: 更新字典,可包含:
                - content: 新内容 (触发完整重建)
                - importance: 新重要性
                - metadata: 元数据更新

        Returns:
            bool: 是否更新成功
        """
        # 获取当前记忆
        memory = await self.get_memory(memory_id)
        if not memory:
            logger.error(f"[更新] 记忆不存在 (memory_id={memory_id})")
            return False

        # 解析 metadata（可能是JSON字符串）
        current_metadata = memory.get("metadata", {})
        if isinstance(current_metadata, str):
            import json

            try:
                current_metadata = json.loads(current_metadata)
            except (json.JSONDecodeError, TypeError):
                current_metadata = {}
        elif not isinstance(current_metadata, dict):
            current_metadata = {}

        # 处理内容更新 (需要重建所有索引)
        if "content" in updates:
            new_content = updates["content"]
            if not new_content or not new_content.strip():
                return False

            try:
                importance = clamp_float(
                    updates.get("importance", current_metadata.get("importance", 0.5)),
                    default=0.5,
                )

                # 构建新元数据
                new_metadata = current_metadata.copy()
                metadata_patch = updates.get("metadata")
                if isinstance(metadata_patch, dict):
                    new_metadata.update(metadata_patch)
                new_metadata["updated_at"] = time.time()
                new_metadata["previous_id"] = memory_id  # 记录旧ID
                new_metadata["importance"] = importance

                # 【改进】先创建新记忆，再删除旧记忆（避免数据丢失）
                logger.info(f"[更新] 开始内容更新流程 (old_id={memory_id})")

                new_memory_id = await self.replace_memory(
                    memory_id,
                    content=new_content,
                    importance=importance,
                    metadata=new_metadata,
                )

                logger.info(
                    f"[更新] 内容更新完成 (old_id={memory_id} → new_id={new_memory_id})"
                )
                self._invalidate_search_cache()
                return True

            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(
                    f"[更新] 内容更新失败 (memory_id={memory_id}): {e}", exc_info=True
                )
                return False

        # 处理非内容的元数据更新（不需要重建索引）
        metadata_updates = {}

        if "importance" in updates:
            metadata_updates["importance"] = clamp_float(
                updates["importance"], default=0.5
            )

        if "metadata" in updates:
            metadata_updates.update(updates["metadata"])

        if metadata_updates:
            # 确保 current_metadata 是字典（再次检查）
            if not isinstance(current_metadata, dict):
                import json

                try:
                    current_metadata = (
                        json.loads(current_metadata)
                        if isinstance(current_metadata, str)
                        else {}
                    )
                except (json.JSONDecodeError, TypeError):
                    current_metadata = {}

            # 合并元数据
            current_metadata.update(metadata_updates)
            current_metadata["updated_at"] = time.time()

            # 【改进】使用增强的update_metadata确保三库同步
            if self.hybrid_retriever is None:
                logger.error("混合检索器未初始化")
                return False
            success = await self.hybrid_retriever.update_metadata(
                memory_id, metadata_updates
            )

            if success:
                logger.info(f"[更新] 元数据更新成功 (memory_id={memory_id})")
                latest = await self.get_memory(memory_id)
                latest_metadata = self._safe_json_dict(latest.get("metadata")) if latest else {}
                profile_manager = getattr(self, "user_profile_manager", None)
                if "status" in metadata_updates and profile_manager is not None:
                    await profile_manager.set_source_suppressed(
                        [memory_id], not latest or latest_metadata.get("status", "active") != "active")
                # 仅当更新触及图谱提取依赖的字段时才重建图谱索引；
                # 状态/类型等纯元数据编辑重建整图（删节点+FAISS 落盘）纯属浪费
                graph_affecting = metadata_updates.keys() & {
                    "participants",
                    "participant_identities",
                    "topics",
                    "key_facts",
                    "canonical_summary",
                    "session_id",
                    "persona_id",
                    "importance",
                    "create_time",
                    "summary_schema_version",
                    "source_window",
                }
                if (graph_affecting and self.graph_memory_manager is not None
                        and latest and latest_metadata.get("status", "active") == "active"):
                    await self.graph_memory_manager.index_memory(
                        memory_id,
                        latest["text"],
                        latest_metadata,
                    )
                self._invalidate_search_cache()
            else:
                logger.error(f"[更新] 元数据更新失败 (memory_id={memory_id})")

            return success

        return True


    async def _replacement_snapshot(self, memory_id: int) -> dict | None:
        """Read the primary record and source together; database errors propagate."""
        if self.db_connection is None:
            raise RuntimeError("数据库连接未初始化")
        async with self.db_connection.execute(
            "SELECT d.text,d.metadata,s.source_json FROM documents d "
            "LEFT JOIN memory_sources s ON s.memory_id=d.id WHERE d.id=?", (int(memory_id),),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        return {"text": row[0], "metadata": self._safe_json_dict(row[1]),
                "source_messages": json.loads(row[2]) if row[2] else []}


    def _replacement_snapshot_matches(self, current: dict | None, expected: dict) -> bool:
        if current is None or current.get("text") != expected.get("text"):
            return False
        volatile = {"last_access_time", "access_count"}
        current_metadata = self._safe_json_dict(current.get("metadata"))
        expected_metadata = self._safe_json_dict(expected.get("metadata"))
        if {k: v for k, v in current_metadata.items() if k not in volatile} != {
            k: v for k, v in expected_metadata.items() if k not in volatile
        }:
            return False
        return "source_messages" not in expected or current["source_messages"] == expected["source_messages"]


    async def _rollback_replacement_if_original_exists(self, old_id: int, new_id: int) -> None:
        try:
            original = await self._replacement_snapshot(old_id)
        except Exception:
            logger.error("[更新] 无法核实旧记忆是否保留，保留新副本避免数据丢失", exc_info=True)
            return
        if original is not None:
            if not await self.delete_memory(new_id):
                logger.error(f"[更新] 回滚新记忆失败 (memory_id={new_id})")


    @serialize_memory_mutation
    async def replace_memory(
        self,
        memory_id: int,
        *,
        content: str,
        metadata: dict[str, Any],
        importance: float,
        expected_memory: dict[str, Any] | None = None,
        expected_source: list[dict[str, Any]] | None = None,
        preserved_atom_lifecycle: list[dict[str, Any]] | None = None,
        prepared_callback: Callable[[int, dict[str, Any]], Awaitable[None]] | None = None,
    ) -> int:
        """Replace one memory and rebuild all derived data with a new ID."""
        operation = memory_mutation_task(self, self._replace_memory_impl(
            memory_id, content=content, metadata=metadata, importance=importance,
            expected_memory=expected_memory, expected_source=expected_source,
            preserved_atom_lifecycle=preserved_atom_lifecycle,
            prepared_callback=prepared_callback,
        ))
        try:
            return await asyncio.shield(operation)
        except asyncio.CancelledError:
            # Cancel the mutation owner, then let it finish its compensation.
            # Only that owner controls the shielded add child during shutdown.
            if not operation.done():
                operation.cancel()
            try:
                await settle_memory_mutation_task(operation)
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.warning("[更新] 取消时替换任务收尾失败", exc_info=True)
            raise


    async def _replace_memory_impl(
        self, memory_id: int, *, content: str, metadata: dict[str, Any], importance: float,
        expected_memory: dict[str, Any] | None = None,
        expected_source: list[dict[str, Any]] | None = None,
        preserved_atom_lifecycle: list[dict[str, Any]] | None = None,
        prepared_callback: Callable[[int, dict[str, Any]], Awaitable[None]] | None = None,
    ) -> int:
        current = await self._replacement_snapshot(memory_id)
        if not current:
            raise ValueError(f"记忆不存在 (memory_id={memory_id})")
        if not content or not content.strip():
            raise ValueError("记忆内容不能为空")
        if expected_memory is not None and not self._replacement_snapshot_matches(current, expected_memory):
            raise RuntimeError("记忆在处理期间已修改，请刷新后重试")
        if expected_source is not None and current["source_messages"] != expected_source:
            raise RuntimeError("记忆原文在处理期间已修改，请刷新后重试")

        current_metadata = self._safe_json_dict(current.get("metadata"))
        source_messages = current["source_messages"]
        replacement_metadata = current_metadata.copy()
        replacement_metadata.update(metadata or {})
        replacement_metadata["previous_id"] = memory_id
        replacement_metadata["updated_at"] = time.time()
        replacement_metadata["create_time"] = current_metadata.get("create_time")
        normalized_importance = clamp_float(importance, default=0.5)
        replacement_metadata["importance"] = normalized_importance

        session_id = replacement_metadata.get("session_id")
        persona_id = replacement_metadata.get("persona_id")
        raw_key_facts = replacement_metadata.get("key_facts")
        raw_topics = replacement_metadata.get("topics")
        raw_participants = replacement_metadata.get("participants")
        key_facts = raw_key_facts if isinstance(raw_key_facts, list) else []
        topics = raw_topics if isinstance(raw_topics, list) else []
        participants = (
            raw_participants if isinstance(raw_participants, list) else []
        )
        atoms = []
        # An explicit empty lifecycle plus no historical atom marker restores
        # unatomized text as text. Reclassifying its old facts would mark them
        # forgotten and make a successful rollback invisible to recall.
        # Empty lifecycle with a marker still means cleaned atoms and must
        # retain the existing forgotten-atom behavior below.
        restoring_unatomized = preserved_atom_lifecycle == [] and not replacement_metadata.get("atom_types")
        if self.atom_enabled and not restoring_unatomized:
            atoms = classify_atoms(
                key_facts=key_facts,
                topics=topics,
                participants=participants,
                parent_importance=normalized_importance,
                session_id=session_id,
                persona_id=persona_id,
            )
            old_snapshots = preserved_atom_lifecycle if preserved_atom_lifecycle is not None else current_metadata.get("archived_atom_lifecycle")
            if preserved_atom_lifecycle is None and (current_metadata.get("status", "active") != "archived" or not isinstance(old_snapshots, list)):
                old_snapshots = await self.snapshot_archived_atom_lifecycle(memory_id)
            lifecycle_by_key = {
                (row.get("content"), row.get("atom_type")): row
                for row in old_snapshots if isinstance(row, dict)
            }
            for atom in atoms:
                previous = lifecycle_by_key.get((atom.content, atom.atom_type.value))
                if previous is None:
                    if preserved_atom_lifecycle is not None or (current_metadata.get("atom_types") and atom.content in (current_metadata.get("key_facts") or [])):
                        # Maintenance may have purged its atom while the historical
                        # summary remains. An unrelated edit cannot restate it.
                        atom.status = AtomStatus.FORGOTTEN
                        original_time = safe_float(current_metadata.get("create_time"), default=time.time())
                        atom.expires_at = max(1.0, min(time.time(), original_time))
                    continue
                for field in ("created_at", "last_accessed_at", "last_reinforced_at", "event_time",
                              "ttl_days", "expires_at", "reinforcement_count"):
                    if field in previous:
                        setattr(atom, field, previous[field])
                atom.status = AtomStatus(previous.get("status", "active"))
                atom.decay_type = DecayType(previous.get("decay_type", "exponential"))
        # The old archive snapshot belongs to its old facts, not the replacement.
        replacement_metadata.pop("archived_atom_lifecycle", None)

        new_memory_id: int | None = None
        add_task = memory_mutation_task(self,
            self.add_memory(
                content=content,
                session_id=session_id,
                persona_id=persona_id,
                importance=normalized_importance,
                metadata=replacement_metadata,
                atoms=atoms,
                preserve_create_time=True,
                source_messages=source_messages or None,
                preserve_atom_lifecycle=True,
            ), track=False,
        )
        try:
            new_memory_id = await asyncio.shield(add_task)
            if not isinstance(new_memory_id, int) or isinstance(new_memory_id, bool) or new_memory_id <= 0:
                new_memory_id = None
                raise RuntimeError("新记忆创建失败")
            async with self.db_connection.execute(
                "SELECT 1 FROM memory_write_ops WHERE memory_id=? AND status IN ('pending','needs_repair') LIMIT 1",
                (new_memory_id,),
            ) as cursor:
                if await cursor.fetchone() is not None:
                    raise RuntimeError("新记忆尚未完整写入，保留旧记忆")
            if replacement_metadata.get("status", "active") == "archived":
                snapshot = await self.snapshot_archived_atom_lifecycle(new_memory_id)
                if not await self.update_memory(new_memory_id, {"metadata": {"archived_atom_lifecycle": snapshot}}):
                    raise RuntimeError("新记忆归档快照保存失败")
                await self.db_connection.execute(
                    "DELETE FROM livingmemory_memories_fts WHERE doc_id=?", (new_memory_id,),
                )
                await self.db_connection.commit()
                embedding_delete = getattr(getattr(self.faiss_db, "embedding_storage", None), "delete", None)
                if callable(embedding_delete):
                    await embedding_delete([new_memory_id])
                else:
                    await self._set_index_rebuild_required(True)
                await self._delete_graph_and_atoms_for_batch([new_memory_id])
            if not self._replacement_snapshot_matches(await self._replacement_snapshot(memory_id), current):
                raise RuntimeError("记忆在处理期间已修改，请刷新后重试")
            # Save the recovery journal while the original still exists. A
            # failed journal write follows the existing new-copy compensation.
            if prepared_callback is not None:
                await prepared_callback(new_memory_id, await self._replacement_snapshot(new_memory_id))
            if not await self.delete_memory(memory_id):
                raise RuntimeError("旧记忆删除失败")
            self._invalidate_search_cache()
            return new_memory_id
        except asyncio.CancelledError:
            if new_memory_id is None:
                try:
                    new_memory_id = await settle_memory_mutation_task(add_task)
                except Exception:
                    logger.debug(
                        "[更新] 取消路径下等待新记忆创建任务失败，按未创建处理",
                        exc_info=True,
                    )
                    new_memory_id = None
            if not isinstance(new_memory_id, int) or isinstance(new_memory_id, bool) or new_memory_id <= 0:
                new_memory_id = None
            if new_memory_id is not None:
                await settle_memory_mutation_task(memory_mutation_task(
                    self, self._rollback_replacement_if_original_exists(memory_id, new_memory_id),
                ))
            self._invalidate_search_cache()
            raise
        except Exception:
            if new_memory_id is not None:
                try:
                    await self._rollback_replacement_if_original_exists(memory_id, new_memory_id)
                except Exception:
                    logger.error(
                        f"[更新] 回滚新记忆失败 (memory_id={new_memory_id})",
                        exc_info=True,
                    )
            self._invalidate_search_cache()
            raise


    @serialize_memory_mutation
    async def delete_memory(self, memory_id: int) -> bool:
        """
        删除记忆

        Args:
            memory_id: 记忆ID

        Returns:
            bool: 是否删除成功
        """

        op_id = await self._start_write_op(
            "delete",
            {"memory_id": memory_id},
            memory_id=memory_id,
        )

        # hybrid_retriever.delete_memory() 内部已按顺序删除 BM25、向量索引和 documents 表
        if self.hybrid_retriever is None:
            logger.error("混合检索器未初始化")
            await self._advance_write_op(
                op_id,
                "document_delete_failed",
                status="failed",
                error="hybrid retriever not initialized",
            )
            return False
        success = await self.hybrid_retriever.delete_memory(memory_id)
        if not success:
            await self._advance_write_op(
                op_id,
                "document_delete_failed",
                status="failed",
                error="document/vector delete failed",
            )
            return False

        await self._advance_write_op(op_id, "document_deleted", memory_id=memory_id)
        if self.db_connection is not None:
            await self.db_connection.execute(
                "DELETE FROM memory_sources WHERE memory_id = ?", (memory_id,)
            )
            await self.db_connection.commit()

        needs_repair = False
        try:
            if self.graph_memory_manager is not None:
                await self.graph_memory_manager.delete_memory(memory_id)
            await self._advance_write_op(op_id, "graph_deleted", memory_id=memory_id)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            await self._advance_write_op(
                op_id,
                "graph_delete_failed",
                status="needs_repair",
                memory_id=memory_id,
                error=str(e),
            )
            needs_repair = True
            logger.error(
                f"[MemoryEngine] 图记忆删除失败，已标记待修复 (memory_id={memory_id})",
                exc_info=True,
            )

        try:
            if self.atom_store is not None:
                await self.atom_store.delete_by_parent(memory_id)
            await self._advance_write_op(op_id, "atoms_deleted", memory_id=memory_id)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            await self._advance_write_op(
                op_id,
                "atom_delete_failed",
                status="needs_repair",
                memory_id=memory_id,
                error=str(e),
            )
            needs_repair = True
            logger.error(
                f"[MemoryEngine] 记忆原子删除失败，已标记待修复 (memory_id={memory_id})",
                exc_info=True,
            )

        if not needs_repair:
            await self._advance_write_op(
                op_id,
                "completed",
                status="completed",
                memory_id=memory_id,
            )
        self._invalidate_search_cache()
        return success


    async def get_session_memories(
        self,
        session_id: str,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """
        获取会话的所有记忆（使用分批处理和数据库排序优化）

        Args:
            session_id: 会话ID(应传入完整的unified_msg_origin格式)
            limit: 限制数量

        Returns:
            List[Dict]: 记忆列表
        """
        # 【关键修改】不再提取UUID，直接使用完整的session_id进行匹配
        # 因为现在数据库中存储的就是完整的unified_msg_origin格式

        # 使用数据库层面的过滤、排序和分页，避免加载所有数据
        try:
            if self.db_connection is None:
                return []

            cursor = await self.db_connection.execute(
                """
                SELECT id, text, metadata
                FROM documents
                WHERE json_extract(metadata, '$.session_id') = ?
                ORDER BY CAST(json_extract(metadata, '$.create_time') AS REAL) DESC
                LIMIT ?
                """,
                (session_id, limit),
            )
            rows = await cursor.fetchall()

            safe_json_dict = self._safe_json_dict
            parsed = await asyncio.to_thread(
                lambda: [safe_json_dict(r["metadata"]) for r in rows]
            )

            memories = []
            for row, metadata in zip(rows, parsed):
                memories.append(
                    {
                        "id": int(row["id"]),
                        "text": row["text"],
                        "metadata": metadata,
                    }
                )

            return memories
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning(
                f"[MemoryEngine] 获取会话记忆失败 (session_id={session_id})",
                exc_info=True,
            )
            return []

