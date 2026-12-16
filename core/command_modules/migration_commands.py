"""旧数据迁移与作用域迁移相关命令处理 Mixin。"""

import os
from collections.abc import AsyncGenerator
from pathlib import Path

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageEventResult

from ..i18n_backend import t, t_list
from .maintenance_commands import _human_bytes

# /anam migrate 的模式别名 → 规范化动作
_MIGRATE_MODES: dict[str, str] = {
    "": "preview",
    "preview": "preview",
    "dry": "preview",
    "dry-run": "preview",
    "dryrun": "preview",
    "check": "preview",
    "plan": "preview",
    "exec": "exec",
    "run": "exec",
    "apply": "exec",
    "yes": "exec",
    "confirm": "exec",
    "force": "force",
    "overwrite": "force",
}


class MigrationCommandsMixin:
    """旧插件迁移、对账与作用域迁移命令。"""

    def _resolve_data_dir(self) -> str | None:
        """定位插件数据目录（迁移与存储维护命令依赖）。"""
        if self.data_dir:
            return str(self.data_dir)
        db_path = getattr(self.memory_engine, "db_path", None)
        if not db_path:
            return None
        try:
            return str(Path(db_path).parent)
        except (OSError, TypeError, ValueError):
            return None


    def _build_legacy_migrator(self):
        """构造 LegacyMigrator，返回 (migrator, error_message)。"""
        data_dir = self._resolve_data_dir()
        if not data_dir:
            return None, t("migrate.data_dir_unavailable")

        from ..managers.legacy_migrator import LegacyMigrator

        legacy_name = ""
        if self.config_manager:
            legacy_name = self.config_manager.get(
                "migration_settings.legacy_plugin_name", ""
            )
        return LegacyMigrator(data_dir, legacy_name or None), None


    def _engine_holds_database(self) -> bool:
        """记忆引擎是否正持有主库连接（此时覆盖库文件会损坏数据）。"""
        if self.memory_engine is None:
            return False
        return getattr(self.memory_engine, "db_connection", None) is not None


    async def handle_migrate(
        self, event: AstrMessageEvent, mode: str = "preview"
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /anam migrate 命令 - 把旧版 LivingMemory 的数据导入本插件"""
        action = _MIGRATE_MODES.get((mode or "preview").strip().lower())
        if action is None:
            yield event.plain_result(t("migrate.invalid_mode", mode=mode))
            return

        migrator, error = self._build_legacy_migrator()
        if migrator is None:
            yield event.plain_result(error or t("migrate.data_dir_unavailable"))
            return

        try:
            if action == "preview":
                yield event.plain_result(t("migrate.preview_starting"))
                yield event.plain_result(await migrator.preview_async())
                yield event.plain_result(t("migrate.preview_hint"))
                return

            # 覆盖一个已被引擎打开的 SQLite 文件必然损坏数据，因此运行期直接拒绝 force
            if action == "force" and self._engine_holds_database():
                yield event.plain_result(t("migrate.engine_busy"))
                return

            yield event.plain_result(t("migrate.exec_starting"))
            result = await migrator.migrate_async(force=(action == "force"))

            lines: list[str] = [str(result.get("message") or t("common.unknown_error"))]
            if result.get("ok"):
                migrated = result.get("migrated") or []
                if migrated:
                    lines.append("")
                    lines.append(
                        t(
                            "migrate.migrated_items",
                            items=", ".join(str(item) for item in migrated),
                        )
                    )
                report_path = result.get("report_path")
                if report_path:
                    lines.append(t("migrate.report_path", path=report_path))
                lines.append("")
                lines.append(t("migrate.next_steps"))
            else:
                reason = str(result.get("reason") or "unknown")
                lines.append("")
                lines.append(t("migrate.failed_hint", reason=reason))
                if reason in ("target_occupied", "already_migrated"):
                    lines.append("")
                    lines.append(t("migrate.engine_busy"))

            yield event.plain_result("\n".join(lines))

        except Exception as e:
            logger.error(f"迁移旧插件数据失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("migrate.action_name"),
                    e,
                    t_list("error.suggestions.migrate"),
                )
            )


    async def handle_migrate_verify(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """处理 /anam migrate-verify 命令 - 逐表对账旧库与新库"""
        migrator, error = self._build_legacy_migrator()
        if migrator is None:
            yield event.plain_result(error or t("migrate.data_dir_unavailable"))
            return

        try:
            yield event.plain_result(t("migrate_verify.starting"))
            report = await migrator.verify_async()
            yield event.plain_result(
                report.get("message") or type(migrator).render_verify(report)
            )
        except Exception as e:
            logger.error(f"迁移对账失败: {e}", exc_info=True)
            yield event.plain_result(
                self._format_error_message(
                    t("migrate_verify.action_name"),
                    e,
                    t_list("error.suggestions.migrate_verify"),
                )
            )


    async def handle_migrate_scope(self, event, source: str, target: str,
                                   mode: str = "preview", fingerprint: str = "", persona: str = ""):
        """Explicit administrator scope migration; profiles retain their own boundary."""
        from ..managers.scope_migrator import ScopeMigrator

        try:
            migrator = ScopeMigrator(self.memory_engine, backup_dir=Path(
                self._resolve_data_dir() or Path(self.memory_engine.db_path).parent) / "scope-backups")
            if mode == "preview":
                result = await migrator.preview(source, target, persona_id=persona or None)
                message = (f"作用域迁移预览：{source} → {target}\n"
                           f"记忆 {result['document_count']} 条；原子 {result['atom_count']} 条；"
                           f"图条目 {result['graph_entry_count']} 条\n"
                           f"目标已有 {result['target_document_count']} 条记忆。源会话与人格保留，个人档案仍按原会话隔离。\n"
                           f"预览指纹：{result['fingerprint']}\n"
                           f"执行：/anam migrate-scope {source} {target} apply {result['fingerprint']}"
                           + (f" {persona}" if persona else ""))
            elif mode in ("backup", "apply"):
                if not fingerprint:
                    raise ValueError("请先 preview，并提供该次预览指纹")
                operation = migrator.backup if mode == "backup" else migrator.apply
                result = await operation(source, target, fingerprint, persona_id=persona or None)
                paths = "\n".join(str(path) for path in result.get("backup_paths", []))
                message = ("已创建迁移备份" if mode == "backup" else f"作用域迁移完成，共 {result['document_count']} 条记忆") + f"\n备份：\n{paths}"
            else:
                raise ValueError("mode 必须为 preview、backup 或 apply")
            yield event.plain_result(message)
        except Exception as error:
            logger.warning("作用域迁移失败", exc_info=True)
            paths = "\n".join(str(path) for path in getattr(error, "backup_paths", []))
            yield event.plain_result(f"作用域迁移未完成：{error}" + (f"\n已保留备份：\n{paths}" if paths else ""))

