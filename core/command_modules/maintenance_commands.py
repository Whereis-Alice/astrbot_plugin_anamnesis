"""维护、索引重建、总结与清理相关命令处理 Mixin。"""

import inspect
from collections.abc import AsyncGenerator

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageEventResult

from ..i18n_backend import t, t_list
from ..memory_groups import group_metadata_for_event, group_metadata_from_messages
from ..memory_scope import is_event_memory_allowed, resolve_memory_scope
from ..memory_source import serialize_source_messages


def _human_bytes(num_bytes: int | float | None) -> str:
    """把字节数格式化成人类可读文本。"""
    if not num_bytes:
        return "0 B"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{value:.2f} TB"


class MaintenanceCommandsMixin:
    """索引重建、总结、会话重置、历史清理与数据库压缩命令。"""

    async def handle_rebuild_index(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /anam rebuild-index 命令"""
        if not self.memory_engine or not self.index_validator:
            yield event.plain_result(
                self._component_not_ready_message(
                    "记忆引擎或索引验证器", "/anam rebuild-index"
                )
            )
            return

        try:
            yield event.plain_result(t("rebuild_index.checking"))

            # 检查索引一致性
            status = await self.index_validator.check_consistency()

            if status.is_consistent and not status.needs_rebuild:
                yield event.plain_result(t("rebuild_index.ok", reason=status.reason))
                return

            # 显示当前状态
            status_msg = t(
                "rebuild_index.status_template",
                doc_count=status.documents_count,
                bm25_count=status.bm25_count,
                vec_count=status.vector_count,
                reason=status.reason,
            )
            yield event.plain_result(status_msg)

            # 执行重建
            result = await self.index_validator.rebuild_indexes(self.memory_engine)

            if result["success"]:
                partial_notice = ""
                if result.get("partial"):
                    partial_notice = t(
                        "rebuild_index.partial_notice",
                        ratio=result.get("failure_ratio", 0),
                    )
                switched_str = (
                    t("common.yes") if result.get("switched") else t("common.no")
                )
                result_msg = t(
                    "rebuild_index.result_template",
                    success=result["processed"],
                    failed=result["errors"],
                    total=result["total"],
                    vector_mode=result.get("vector_mode", "unknown"),
                    switched=switched_str,
                    partial_notice=partial_notice,
                )
                yield event.plain_result(result_msg)
            else:
                yield event.plain_result(
                    t(
                        "rebuild_index.failed",
                        message=result.get("message", t("common.unknown_error")),
                    )
                )

        except Exception as e:
            logger.error(f"重建索引失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("rebuild_index.action_name"),
                    e,
                    t_list("error.suggestions.rebuild_index"),
                )
            )


    async def handle_rebuild_graph(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /anam rebuild-graph 命令"""
        if not self.memory_engine:
            yield event.plain_result(
                self._component_not_ready_message("记忆引擎", "/anam rebuild-graph")
            )
            return

        try:
            yield event.plain_result(t("rebuild_graph.starting"))
            result = await self.memory_engine.rebuild_graph_index()
            yield event.plain_result(
                t(
                    "rebuild_graph.success",
                    rebuilt=result.get("rebuilt", 0),
                    skipped=result.get("skipped", 0),
                )
            )
        except Exception as e:
            logger.error(f"重建图记忆失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("rebuild_graph.action_name"),
                    e,
                    t_list("error.suggestions.rebuild_graph"),
                )
            )


    async def handle_webui(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /anam webui 命令"""
        yield event.plain_result(t("webui.guide"))


    async def handle_summarize(
        self, event: AstrMessageEvent, message_count: int | None = None
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /anam summarize 命令 - 立即触发记忆总结"""
        if not self.conversation_manager or not self.memory_engine:
            yield event.plain_result(
                self._component_not_ready_message(
                    "会话管理器或记忆引擎", "/anam summarize"
                )
            )
            return

        session_id = event.unified_msg_origin
        try:
            if not is_event_memory_allowed(self.config_manager, event):
                logger.debug("当前事件不在记忆白名单中，跳过手动总结")
                yield event.plain_result(t("summarize.access_denied"))
                return

            if self.summary_runtime is not None:
                job = await self.summary_runtime.request_summary(
                    session_id, message_count, event=event
                )
                if not job.get("operation_id"):
                    yield event.plain_result(job.get("reason", "该会话已有总结任务在运行"))
                    return
                yield event.plain_result(
                    f"总结任务已启动：{job['operation_id']}，共 {job['total_windows']} 个窗口；可在 WebUI 查看进度。"
                )
                result = await self.summary_runtime.wait(job["operation_id"])
                if result["status"] == "completed":
                    yield event.plain_result(f"总结完成：{result['completed_windows']}/{result['total_windows']} 个窗口，{result['total_messages']} 条消息。")
                else:
                    yield event.plain_result(f"总结任务{result['status']}：{result.get('error', '任务中断')}（已完成 {result['completed_windows']}/{result['total_windows']} 个窗口）")
                return

            revision_reader = getattr(self.conversation_manager, "get_session_revision", None)
            expected_revision = await revision_reader(session_id) if inspect.iscoroutinefunction(revision_reader) else None

            # 获取当前消息数和总结进度
            actual_count = await self.conversation_manager.store.get_message_count(
                session_id
            )
            last_summarized_index = (
                await self.conversation_manager.get_session_metadata(
                    session_id, "last_summarized_index", 0
                )
            )
            try:
                last_summarized_index = int(last_summarized_index)
            except (TypeError, ValueError):
                last_summarized_index = 0

            if message_count is not None:
                try:
                    requested_count = int(message_count)
                except (TypeError, ValueError):
                    requested_count = 0
                if requested_count < 2:
                    yield event.plain_result(t("summarize.invalid_count"))
                    return
                last_summarized_index = max(0, actual_count - requested_count)

            unsummarized = actual_count - last_summarized_index

            if unsummarized < 2:
                yield event.plain_result(
                    t(
                        "summarize.no_new",
                        total=actual_count,
                        index=last_summarized_index,
                    )
                )
                return

            yield event.plain_result(
                t(
                    "summarize.starting",
                    start=last_summarized_index,
                    end=actual_count,
                    count=unsummarized,
                )
            )

            history_messages = await self.conversation_manager.get_messages_range(
                session_id=session_id,
                start_index=last_summarized_index,
                end_index=actual_count,
            )

            if not history_messages:
                yield event.plain_result(t("summarize.fetch_failed"))
                return
            requested_start = last_summarized_index
            summary_end_index = actual_count
            if expected_revision is not None:
                if (await revision_reader(session_id) != expected_revision
                        or len(history_messages) != actual_count - requested_start):
                    yield event.plain_result("会话历史已变化，请重新发起总结。")
                    return
                while history_messages and getattr(history_messages[-1], "role", None) != "assistant":
                    history_messages.pop()
                summary_end_index = requested_start + len(history_messages)
                if len(history_messages) < 2:
                    yield event.plain_result("没有以 Bot 回复结束的完整对话可总结。")
                    return

            # 获取 persona_id
            from ..utils import get_persona_id

            persona_id = await get_persona_id(self.context, event)
            memory_scope = (
                resolve_memory_scope(self.config_manager, event) or session_id
            )

            # 判断是否群聊
            is_group_chat = bool(
                history_messages[0].group_id if history_messages else False
            )
            if not is_group_chat and "GroupMessage" in session_id:
                is_group_chat = True

            if not self._memory_processor:
                yield event.plain_result(
                    self._component_not_ready_message("记忆处理器", "/anam summarize")
                )
                return

            (
                content,
                metadata,
                importance,
            ) = await self._memory_processor.process_conversation(
                messages=history_messages,
                is_group_chat=is_group_chat,
                persona_id=persona_id,
            )

            atoms = self._memory_processor.classify_atoms_from_metadata(
                metadata=metadata,
                parent_importance=importance,
                session_id=memory_scope,
                persona_id=persona_id,
            )

            metadata["source_window"] = {
                "session_id": session_id,
                "start_index": last_summarized_index,
                "end_index": summary_end_index,
                "message_count": len(history_messages),
                "triggered_by": "manual",
            }
            metadata["source_session_id"] = session_id
            if expected_revision is not None:
                metadata["source_revision"] = expected_revision
            source_ids = [message.get("id") if isinstance(message, dict) else getattr(message, "id", None) for message in history_messages]
            if all(isinstance(value, int) and not isinstance(value, bool) and value > 0 for value in source_ids):
                metadata["source_message_ids"] = source_ids
            metadata.update(
                group_metadata_from_messages(history_messages)
                or group_metadata_for_event(event)
            )

            if expected_revision is not None and await revision_reader(session_id) != expected_revision:
                yield event.plain_result("会话历史已变化，本次总结未写入。")
                return
            memory_id = await self.memory_engine.add_memory(
                content=content,
                session_id=memory_scope,
                persona_id=persona_id,
                importance=importance,
                metadata=metadata,
                atoms=atoms,
                source_messages=(
                    serialize_source_messages(history_messages)
                    if importance
                    >= float(
                        self.config_manager.get(
                            "reflection_engine.source_retention_importance_threshold",
                            0.8,
                        )
                    )
                    else None
                ),
            )

            if memory_id is None:
                raise RuntimeError("记忆写入未返回 ID，不能推进总结进度")
            batch = getattr(self.conversation_manager, "update_session_metadata_batch_if_revision", None)
            if expected_revision is not None and inspect.iscoroutinefunction(batch):
                current_cursor = int(await self.conversation_manager.get_session_metadata(session_id, "last_summarized_index", 0) or 0)
                committed = await batch(session_id, {"last_summarized_index": max(current_cursor, summary_end_index), "pending_summary": None}, expected_revision)
                if not committed:
                    await self.memory_engine.undo_summary_write(memory_id, None)
                    yield event.plain_result("会话历史已变化，本次总结已回滚。")
                    return
            else:
                current_cursor = int(await self.conversation_manager.get_session_metadata(session_id, "last_summarized_index", 0) or 0)
                await self.conversation_manager.update_session_metadata(
                    session_id, "last_summarized_index", max(current_cursor, summary_end_index)
                )
                await self.conversation_manager.update_session_metadata(
                    session_id, "pending_summary", None
                )

            topics = ", ".join(metadata.get("topics", [])) or t("common.none")
            yield event.plain_result(
                t(
                    "summarize.success",
                    importance=importance,
                    topics=topics,
                    count=actual_count,
                )
            )

        except Exception as e:
            logger.error(f"手动触发记忆总结失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("summarize.action_name"),
                    e,
                    t_list("error.suggestions.summarize"),
                )
            )


    async def handle_reset(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /anam reset 命令"""
        if not self.conversation_manager:
            yield event.plain_result(
                self._component_not_ready_message("会话管理器", "/anam reset")
            )
            return

        session_id = event.unified_msg_origin
        try:
            await self.conversation_manager.clear_session(session_id)
            message = t("reset.success")
            yield event.plain_result(message)
        except Exception as e:
            logger.error(f"手动重置记忆上下文失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("reset.action_name"),
                    e,
                    t_list("error.suggestions.reset"),
                )
            )


    async def handle_cleanup(
        self, event: AstrMessageEvent, dry_run: bool = False
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /anam cleanup 命令 - 清理 AstrBot 历史消息中的记忆注入片段"""
        session_id = event.unified_msg_origin
        try:
            mode_text = t("cleanup.mode_preview") if dry_run else t("cleanup.mode_exec")
            yield event.plain_result(t("cleanup.starting", mode_text=mode_text))

            # 检查 context 是否可用
            if not self.context:
                yield event.plain_result(t("cleanup.context_unavailable"))
                return

            # 获取当前对话 ID
            cid = await self.context.conversation_manager.get_curr_conversation_id(
                session_id
            )
            if not cid:
                yield event.plain_result(t("cleanup.no_history"))
                return

            # 获取对话历史
            conversation = await self.context.conversation_manager.get_conversation(
                session_id, cid
            )
            if not conversation or not conversation.history:
                yield event.plain_result(t("cleanup.empty_history"))
                return

            # 清理历史消息中的记忆注入片段
            import json
            import re

            from ..base.constants import MEMORY_INJECTION_FOOTER, MEMORY_INJECTION_HEADER

            # 解析 history（字符串格式）
            try:
                history = json.loads(conversation.history)
            except json.JSONDecodeError:
                yield event.plain_result(t("cleanup.parse_failed"))
                return

            # 统计信息
            stats = {
                "scanned": len(history),
                "matched": 0,
                "cleaned": 0,
                "deleted": 0,
            }

            # 编译清理正则
            pattern = re.compile(
                re.escape(MEMORY_INJECTION_HEADER)
                + r".*?"
                + re.escape(MEMORY_INJECTION_FOOTER),
                flags=re.DOTALL,
            )

            # 清理历史消息
            cleaned_history = []
            for msg in history:
                content = msg.get("content", "")
                if not isinstance(content, str):
                    cleaned_history.append(msg)
                    continue

                # 检查是否包含注入标记
                if (
                    MEMORY_INJECTION_HEADER in content
                    and MEMORY_INJECTION_FOOTER in content
                ):
                    stats["matched"] += 1

                    # 清理内容
                    cleaned_content = pattern.sub("", content)
                    cleaned_content = re.sub(r"\n{3,}", "\n\n", cleaned_content).strip()

                    # 如果清理后为空，跳过该消息
                    if not cleaned_content:
                        stats["deleted"] += 1
                        logger.debug(
                            f"[cleanup] 删除纯记忆注入消息: role={msg.get('role')}"
                        )
                        continue

                    # 如果清理后仍有内容，保留清理后的消息
                    if cleaned_content != content:
                        msg_copy = msg.copy()
                        msg_copy["content"] = cleaned_content
                        cleaned_history.append(msg_copy)
                        stats["cleaned"] += 1
                        logger.debug(
                            f"[cleanup] 清理消息内部记忆片段: "
                            f"原长度={len(content)}, 新长度={len(cleaned_content)}"
                        )
                        continue

                cleaned_history.append(msg)

            # 如果不是预演模式，更新数据库
            if not dry_run and (stats["cleaned"] > 0 or stats["deleted"] > 0):
                await self.context.conversation_manager.update_conversation(
                    unified_msg_origin=session_id,
                    conversation_id=cid,
                    history=cleaned_history,
                )
                logger.info(
                    f"[{session_id}] cleanup 已更新 AstrBot 对话历史: "
                    f"清理={stats['cleaned']}, 删除={stats['deleted']}"
                )

            # 格式化结果
            notice = (
                t("cleanup.notice_preview") if dry_run else t("cleanup.notice_exec")
            )
            message = t(
                "cleanup.result_template",
                mode_text=mode_text,
                scanned=stats["scanned"],
                matched=stats["matched"],
                cleaned=stats["cleaned"],
                deleted=stats["deleted"],
                notice=notice,
            )

            yield event.plain_result(message)

        except Exception as e:
            logger.error(f"清理历史消息失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("cleanup.action_name"),
                    e,
                    t_list("error.suggestions.cleanup"),
                )
            )


    async def handle_vacuum(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /anam vacuum 命令 - 清理写操作日志并回收数据库磁盘空间"""
        if not self.memory_engine:
            yield event.plain_result(
                self._component_not_ready_message("记忆引擎", "/anam vacuum")
            )
            return

        try:
            yield event.plain_result(t("vacuum.starting"))
            result = await self.memory_engine.maintain_storage(
                vacuum=True,
                prune_write_ops=True,
                # 手动维护应当把该做的都做掉：图子系统的残留行是主库体积的主要
                # 来源，自动维护为了省开销默认关闭该步骤，手动执行时显式开启。
                prune_graph_orphans=True,
            )

            if not result.get("success"):
                yield event.plain_result(
                    t(
                        "vacuum.failed",
                        error=result.get("error") or t("common.unknown_error"),
                    )
                )
                return

            lines: list[str] = [t("vacuum.result_header")]
            lines.append(
                t(
                    "vacuum.size_line",
                    before=_human_bytes(result.get("db_size_before")),
                    after=_human_bytes(result.get("db_size_after")),
                    wal_before=_human_bytes(result.get("wal_size_before")),
                    wal_after=_human_bytes(result.get("wal_size_after")),
                )
            )
            lines.append(
                t(
                    "vacuum.reclaimed_line",
                    reclaimed=_human_bytes(result.get("bytes_reclaimed")),
                )
            )

            pruned = result.get("pruned") or {}
            write_ops = pruned.get("write_ops") or {}
            if write_ops.get("success"):
                lines.append(
                    t(
                        "vacuum.write_ops_line",
                        deleted=write_ops.get("deleted", 0),
                        remaining=write_ops.get("remaining", 0),
                        unfinished=write_ops.get("remaining_unfinished", 0),
                    )
                )
            graph_pruned = pruned.get("graph") or {}
            if graph_pruned.get("success"):
                lines.append(
                    t(
                        "vacuum.graph_line",
                        summary=graph_pruned.get("summary")
                        or str(graph_pruned.get("deleted", 0)),
                    )
                )

            yield event.plain_result("\n".join(lines))

        except Exception as e:
            logger.error(f"存储回收失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("vacuum.action_name"),
                    e,
                    t_list("error.suggestions.vacuum"),
                )
            )

