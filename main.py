"""
main.py - Anamnesis 插件主文件
负责插件注册、初始化和生命周期管理
"""

import asyncio
import re
from collections.abc import AsyncGenerator
from importlib import metadata as importlib_metadata
from typing import Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageEventResult, filter
from astrbot.api.event.filter import PermissionType, permission_type
from astrbot.api.provider import LLMResponse, ProviderRequest
from astrbot.api.star import Context, Star, StarTools

from .core.base.config_manager import ConfigManager
from .core.command_handler import CommandHandler
from .core.event_handler import EventHandler
from .core.i18n_backend import init as i18n_init
from .core.i18n_backend import t
from .core.managers.backup_manager import BackupManager
from .core.managers.user_profile_manager import UserProfileManager
from .core.memory_scope import is_event_memory_allowed
from .core.passive_group_capture import (
    PassiveGroupCaptureFilter,
    get_active_plugin,
    is_plugin_enabled_for_session,
    is_session_enabled,
    set_active_plugin,
)
from .core.plugin_initializer import PluginInitializer
from .core.tools import MemoryForgetTool, MemoryMemorizeTool, MemorySearchTool

_MIN_ASTRBOT_VERSION = "4.24.2"
_ASTRBOT_DISTRIBUTION_NAMES = ("AstrBot", "astrbot")


def _parse_version(v: str) -> tuple[int, ...]:
    m = re.match(r"v?(\d+(?:\.\d+)*)", v.strip(), re.IGNORECASE)
    if not m:
        return ()
    return tuple(int(x) for x in m.group(1).split("."))


def _version_lt(current: str, minimum: str) -> bool:
    current_parts = _parse_version(current)
    minimum_parts = _parse_version(minimum)
    if not current_parts or not minimum_parts:
        return False
    width = max(len(current_parts), len(minimum_parts))
    return current_parts + (0,) * (width - len(current_parts)) < minimum_parts + (
        0,
    ) * (width - len(minimum_parts))


def _detect_astrbot_version() -> str | None:
    for distribution_name in _ASTRBOT_DISTRIBUTION_NAMES:
        try:
            return importlib_metadata.version(distribution_name)
        except importlib_metadata.PackageNotFoundError:
            continue
        except Exception as exc:
            logger.debug(f"读取 AstrBot 分发版本失败 ({distribution_name}): {exc}")

    for module_name in ("astrbot.core.config.default", "astrbot.core.config"):
        try:
            module = __import__(module_name, fromlist=["VERSION"])
            version_value = getattr(module, "VERSION", None)
        except Exception as exc:
            logger.debug(f"读取 AstrBot 模块版本失败 ({module_name}): {exc}")
            continue
        if version_value:
            return str(version_value)

    return None


_CURRENT_ASTRBOT_VERSION = _detect_astrbot_version()

if _CURRENT_ASTRBOT_VERSION is None:
    logger.debug("未能检测到 AstrBot 版本，跳过 Anamnesis 版本兼容提示")
elif _version_lt(_CURRENT_ASTRBOT_VERSION, _MIN_ASTRBOT_VERSION):
    logger.warning(
        f"AstrBot 版本 {_CURRENT_ASTRBOT_VERSION} 低于推荐版本 {_MIN_ASTRBOT_VERSION}。"
        f"插件 Pages / WebUI 功能可能不可用。建议升级 AstrBot 以获得完整体验。"
    )


class AnamnesisPlugin(Star):
    """Anamnesis 插件主类"""

    def __init__(self, context: Context, config: dict[str, Any]):
        super().__init__(context)
        self.context = context

        # 获取插件数据目录
        data_dir = str(StarTools.get_data_dir("astrbot_plugin_anamnesis"))
        self._data_dir = data_dir

        # 初始化配置管理器（必须先于 BackupManager：后者要读取备份保留策略）
        self.config_manager = ConfigManager(config)

        # 版本变更时自动备份数据（延迟到异步初始化阶段执行，避免 __init__ 中同步 I/O 阻塞）
        # 传入 config_manager 以读取 backup_settings 的保留策略（份数/总体积/跳过阈值）。
        self._backup_manager = BackupManager(data_dir, self.config_manager)

        # 初始化后端 i18n
        i18n_init(config.get("bot_language", "zh"))

        # 初始化插件初始化器
        self.initializer = PluginInitializer(context, self.config_manager, data_dir)

        # 事件处理器和命令处理器（初始化后创建）
        self.event_handler: EventHandler | None = None
        self.command_handler: CommandHandler | None = None
        self.user_profile_manager: UserProfileManager | None = None

        # 后台任务跟踪集合
        self._background_tasks: set[asyncio.Task] = set()
        self._component_init_lock = asyncio.Lock()
        self._llm_tools_registered = False
        self._terminating = False

        self.page_api = None
        from .core.plugin_read_service import PluginReadService
        self.plugin_read_service = PluginReadService(self)
        set_active_plugin(self)

        self._register_official_page_api_if_available()

        # 启动非阻塞的初始化任务
        self._create_tracked_task(self._initialize_plugin())

    async def initialize(self):
        """Register optional contracts in the host's plugin lifecycle scope."""
        if not self.config_manager.get("plugin_service.enabled", False):
            return
        service = getattr(self.context, "service", None)
        if service is None or not callable(getattr(service, "provide", None)):
            logger.warning("跨插件只读服务需要 AstrBot 4.30.4+，其他功能可继续使用")
            return
        try:
            from .service_protocol import MemoryRecallService
        except ImportError:
            logger.warning("宿主尚不支持只读服务契约，已跳过注册")
            return
        service.provide((MemoryRecallService, self.plugin_read_service))
        self.plugin_read_service.registered = True

    def _register_official_page_api_if_available(self) -> None:
        """按需注册官方插件页面 API，避免旧版 AstrBot 因导入失败而无法加载插件。"""
        if not hasattr(self.context, "register_web_api"):
            return

        try:
            from .core.page_api import PluginPageApi
        except Exception as exc:
            logger.warning(
                f"官方插件页面 API 不可用，已跳过注册并保留旧版兼容模式: {exc}"
            )
            return

        try:
            self.page_api = PluginPageApi(self)
            self.page_api.register_routes()
        except Exception as exc:
            self.page_api = None
            logger.warning(
                f"官方插件页面 API 注册失败，已跳过并保留旧版兼容模式: {exc}",
                exc_info=True,
            )

    def _create_tracked_task(self, coro) -> asyncio.Task:
        """创建并跟踪后台任务"""
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    async def _auto_import_legacy_data(self) -> None:
        """首次启动时把旧插件 LivingMemory 的数据目录整体迁移到本插件。

        全过程失败安全：任何异常只记录日志，绝不阻断插件初始化——迁移不是
        启动的必要条件，用户随时可以手动执行 ``/anam migrate exec`` 补做。
        仅当「新目录还没有数据」且「旧目录确实有数据」时才动手，因此可重复调用。
        """
        if not self.config_manager.get("migration_settings.auto_import_legacy", True):
            return
        try:
            from .core.managers.legacy_migrator import LegacyMigrator

            legacy_name = self.config_manager.get(
                "migration_settings.legacy_plugin_name", ""
            )
            migrator = LegacyMigrator(self._data_dir, legacy_name or None)
            if migrator.is_target_populated() or not migrator.has_legacy_data():
                return

            logger.info("检测到旧插件 LivingMemory 的数据，开始自动迁移……")
            report = await migrator.migrate_async()
            if report.get("ok"):
                logger.info(
                    "旧插件数据迁移完成：%s 项，报告见 %s",
                    len(report.get("migrated") or ()),
                    report.get("report_path") or "-",
                )
            else:
                logger.warning(
                    "旧插件数据自动迁移未执行（%s）：%s；可稍后手动执行 /anam migrate exec",
                    report.get("reason"),
                    report.get("message"),
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning(
                "旧插件数据自动迁移失败，将以当前数据目录继续启动", exc_info=True
            )
    async def _initialize_plugin(self):
        """初始化插件"""
        try:
            # 首次启动时把旧插件 LivingMemory 的数据整体搬过来。
            # 必须排在备份之前：否则 BackupManager 会先为空目录写一份无用备份，
            # 迁移完成后还要再备份一次，白白多占几百 MB 磁盘。
            await self._auto_import_legacy_data()

            # 版本变更时自动备份数据（在任何数据库操作之前，通过线程池避免阻塞事件循环）
            await self._backup_manager.backup_if_needed_async()

            # 执行初始化
            success = await self.initializer.initialize()

            if success:
                await self._ensure_runtime_components()

        except Exception as e:
            logger.error(f"插件初始化失败: {e}", exc_info=True)

    async def _ensure_runtime_components(self) -> bool:
        """确保运行期组件（事件/命令处理器、WebUI）已就绪"""
        if self._terminating:
            return False
        if not self.initializer.is_initialized:
            return False

        async with self._component_init_lock:
            if self._terminating:
                return False
            # 检查必要组件是否初始化成功
            if not all(
                [
                    self.initializer.memory_engine,
                    self.initializer.memory_processor,
                    self.initializer.conversation_manager,
                ]
            ):
                logger.error("插件初始化不完整：部分核心组件未能初始化")
                return False

            # 创建事件处理器（幂等）
            if self.user_profile_manager is None:
                self.user_profile_manager = UserProfileManager(
                    self.config_manager, self.initializer.conversation_manager
                )
            self.initializer.memory_engine.user_profile_manager = self.user_profile_manager
            self.user_profile_manager.memory_engine = self.initializer.memory_engine
            if not self.event_handler:
                self.event_handler = EventHandler(
                    context=self.context,
                    config_manager=self.config_manager,
                    memory_engine=self.initializer.memory_engine,  # type: ignore[arg-type]
                    memory_processor=self.initializer.memory_processor,  # type: ignore[arg-type]
                    conversation_manager=self.initializer.conversation_manager,  # type: ignore[arg-type]
                    consolidation_manager=self.initializer.consolidation_manager,
                    user_profile_manager=self.user_profile_manager,
                )
                await self.event_handler.summary_runtime.start()

            # 创建命令处理器（幂等）
            if not self.command_handler:
                self.command_handler = CommandHandler(
                    context=self.context,
                    config_manager=self.config_manager,
                    memory_engine=self.initializer.memory_engine,
                    conversation_manager=self.initializer.conversation_manager,
                    index_validator=self.initializer.index_validator,
                    memory_processor=self.initializer.memory_processor,
                    initialization_status_callback=self._get_initialization_status_message,
                    data_dir=self._data_dir,
                    user_profile_manager=self.user_profile_manager,
                    summary_runtime=self.event_handler.summary_runtime,
                )

            self._register_agent_tools_if_needed()

        return True

    def _register_agent_tools_if_needed(self) -> None:
        """在核心组件就绪后注册 Agent 工具（回忆/写入/删除）。"""
        if self._llm_tools_registered:
            return
        if not self.initializer.memory_engine or not self.initializer.memory_processor:
            return

        tools = []
        if self.config_manager.get("agent_tools.enable_recall_tool", True):
            tools.append(
                MemorySearchTool(
                    context=self.context,
                    config_manager=self.config_manager,
                    memory_engine=self.initializer.memory_engine,
                )
            )
            if self.config_manager.get("agent_tools.agentic_recall_enabled", False):
                from .core.tools.memory_evidence_tool import MemoryEvidenceTool
                tools[-1].parameters["properties"].update({
                    "speaker": {"type": "string", "description": "Exact participant ID or name"},
                    "start_time": {"type": "string", "description": "Inclusive epoch seconds or ISO-8601 time"},
                    "end_time": {"type": "string", "description": "Exclusive epoch seconds or ISO-8601 time"},
                    "exclude_ids": {"type": "array", "items": {"type": "integer"}},
                    "cursor": {"type": "string", "description": "next_cursor from the same query and filters"},
                })
                tools.append(MemoryEvidenceTool(context=self.context, config_manager=self.config_manager,
                                                memory_engine=self.initializer.memory_engine))
        if self.config_manager.get("agent_tools.enable_memorize_tool", False):
            tools.append(
                MemoryMemorizeTool(
                    context=self.context,
                    config_manager=self.config_manager,
                    memory_engine=self.initializer.memory_engine,
                    memory_processor=self.initializer.memory_processor,
                )
            )
        if self.config_manager.get("agent_tools.enable_forget_tool", False):
            tools.append(
                MemoryForgetTool(
                    context=self.context,
                    config_manager=self.config_manager,
                    memory_engine=self.initializer.memory_engine,
                    user_profile_manager=getattr(self, "user_profile_manager", None),
                )
            )

        if self.config_manager.get("agent_tools.enable_correction_plan_tool", False):
            from .core.tools.memory_correction_plan_tool import MemoryCorrectionPlanTool
            tools.append(MemoryCorrectionPlanTool(context=self.context, config_manager=self.config_manager,
                memory_engine=self.initializer.memory_engine, memory_processor=self.initializer.memory_processor))

        if tools:
            self.context.add_llm_tools(*tools)
        # 标记注册流程完成，后续不再重复检查。
        # 若用户中途修改 agent_tools 开关，需要重载插件才能生效。
        self._llm_tools_registered = True

    def _schedule_passive_group_capture(self, event: AstrMessageEvent) -> None:
        """Schedule full group capture from a filter without waking the message."""
        if self._terminating or not self.initializer.is_initialized:
            return
        self._create_tracked_task(self._run_passive_group_capture(event))

    async def _run_passive_group_capture(self, event: AstrMessageEvent) -> None:
        try:
            if not await is_session_enabled(event.unified_msg_origin):
                logger.debug(
                    f"[{event.unified_msg_origin}] 当前会话已关闭，"
                    "跳过被动群聊消息捕获"
                )
                return
            if not await is_plugin_enabled_for_session(event.unified_msg_origin):
                logger.debug(
                    f"[{event.unified_msg_origin}] Anamnesis 已在当前会话禁用，"
                    "跳过被动群聊消息捕获"
                )
                return
            if not await self._ensure_runtime_components():
                logger.debug("插件组件未就绪，跳过被动群聊消息捕获")
                return
            if not self.event_handler:
                return
            await self.event_handler.handle_all_group_messages(event)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"被动群聊消息捕获失败: {e}", exc_info=True)

    async def _ensure_plugin_ready(self) -> tuple[bool, str]:
        """确保插件已完成初始化并且运行期组件可用"""
        if not await self.initializer.ensure_initialized():
            return False, self._get_initialization_status_message()

        if not await self._ensure_runtime_components():
            return (
                False,
                t("command.core_not_ready"),
            )

        return True, ""

    def _get_initialization_status_message(self) -> str:
        """获取初始化状态的用户友好消息"""
        if self.initializer.is_initialized:
            return t("init.ready")
        elif self.initializer.is_failed:
            return t(
                "init.failed",
                error=self.initializer.error_message or t("common.unknown_error"),
            )
        else:
            return t(
                "init.in_progress",
                attempts=self.initializer._provider_check_attempts,
            )

    @staticmethod
    def _command_handler_not_ready_message() -> str:
        """命令处理器未就绪时的提示"""
        return t("command.not_ready")

    # ==================== 事件钩子 ====================

    @filter.custom_filter(PassiveGroupCaptureFilter, False)
    async def handle_all_group_messages(self, event: AstrMessageEvent):
        """[Passive Filter Hook] Capture group messages without waking AstrBot."""
        # PassiveGroupCaptureFilter schedules the capture task and always returns
        # False, so AstrBot will not invoke this handler or mark the event as wake.
        return

    @filter.on_llm_request()
    async def handle_memory_recall(self, event: AstrMessageEvent, req: ProviderRequest):
        """[Event Hook] Query and inject long-term memory before LLM request"""
        if not self.initializer.is_initialized or not self.event_handler:
            logger.debug("插件未完成初始化，跳过记忆召回")
            return

        if not self.event_handler:
            return

        await self.event_handler.handle_memory_recall(event, req)

    @filter.on_llm_response()
    async def handle_memory_reflection(
        self, event: AstrMessageEvent, resp: LLMResponse
    ):
        """[Event Hook] Check if reflection and memory storage is needed after LLM response"""
        if not self.initializer.is_initialized or not self.event_handler:
            logger.debug("插件未完成初始化，跳过记忆反思")
            return

        if not self.event_handler:
            return

        await self.event_handler.handle_memory_reflection(event, resp)

    @filter.after_message_sent()
    async def handle_session_reset(self, event: AstrMessageEvent, *_args):
        """[Event Hook] After message sent, check if plugin session context needs clearing (/reset or /new)"""
        if not (
            event.get_extra("_clean_group_context_session", False)
            or event.get_extra("_clean_ltm_session", False)
        ):
            return

        ready, _ = await self._ensure_plugin_ready()
        if not ready:
            return

        if not self.event_handler:
            return

        await self.event_handler.handle_session_reset(event)

    # ==================== 命令处理 ====================

    @filter.command_group("anam", alias={"amem"})
    def anam(self):
        """Long-term memory management command group /anam"""
        pass

    @permission_type(PermissionType.ADMIN)
    @anam.command("status", priority=10)
    async def status(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Show memory system status"""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return
        async for message in self.command_handler.handle_status(event):
            yield message

    @permission_type(PermissionType.ADMIN)
    @anam.command("search", priority=10)
    async def search(
        self, event: AstrMessageEvent, query: str, k: int = 5
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Search memories"""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return

        async for message in self.command_handler.handle_search(event, query, k):
            yield message

    @permission_type(PermissionType.ADMIN)
    @anam.command("forget")
    async def forget(
        self, event: AstrMessageEvent, doc_id: int
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Delete specified memory"""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return

        async for message in self.command_handler.handle_forget(event, doc_id):
            yield message

    @anam.command("profile")
    async def profile(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """Show the calling user's own long-term profile."""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return
        if not is_event_memory_allowed(self.config_manager, event):
            yield event.plain_result("当前用户无记忆访问权限。")
            return
        if self.user_profile_manager is None:
            yield event.plain_result("用户档案尚未就绪。")
            return
        facts = await self.user_profile_manager.get_profile(event)
        if not facts:
            yield event.plain_result("当前用户没有档案条目。")
            return
        lines = ["当前用户档案："]
        lines.extend(
            f"- {fact['profile_key']} [{fact['category']}]：{fact['value']}"
            for fact in facts
        )
        yield event.plain_result("\n".join(lines))

    @anam.command("profile-clear")
    async def profile_clear(
        self, event: AstrMessageEvent, key: str = ""
    ) -> AsyncGenerator[MessageEventResult, None]:
        """Delete one profile key, or the calling user's entire profile."""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return
        if not is_event_memory_allowed(self.config_manager, event):
            yield event.plain_result("当前用户无记忆访问权限。")
            return
        if self.user_profile_manager is None:
            yield event.plain_result("用户档案尚未就绪。")
            return
        count = await self.user_profile_manager.delete_profile(event, key or None)
        yield event.plain_result(f"已删除 {count} 条当前用户档案。")

    @permission_type(PermissionType.ADMIN)
    @anam.command("rebuild-index")
    async def rebuild_index(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Manually rebuild index"""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return

        async for message in self.command_handler.handle_rebuild_index(event):
            yield message

    @permission_type(PermissionType.ADMIN)
    @anam.command("rebuild-graph")
    async def rebuild_graph(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Manually rebuild graph memory index"""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return

        async for message in self.command_handler.handle_rebuild_graph(event):
            yield message

    @permission_type(PermissionType.ADMIN)
    @anam.command("webui")
    async def webui(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Show WebUI access information"""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return

        async for message in self.command_handler.handle_webui(event):
            yield message

    @permission_type(PermissionType.ADMIN)
    @anam.command("summarize")
    async def summarize(
        self, event: AstrMessageEvent, message_count: int | None = None
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Immediately trigger memory summarization for current session"""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return

        async for message in self.command_handler.handle_summarize(
            event, message_count
        ):
            yield message

    @permission_type(PermissionType.ADMIN)
    @anam.command("reset")
    async def reset(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Reset long-term memory context for current session"""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return

        async for message in self.command_handler.handle_reset(event):
            yield message

    @permission_type(PermissionType.ADMIN)
    @anam.command("cleanup")
    async def cleanup(
        self, event: AstrMessageEvent, mode: str = "preview"
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Clean up memory injection fragments from historical messages

        Args:
            mode: Execution mode, "preview" (default) for rehearsal, "exec" for actual cleanup
        """
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return

        # 判断是否为执行模式
        dry_run = mode.lower() != "exec"

        async for message in self.command_handler.handle_cleanup(
            event, dry_run=dry_run
        ):
            yield message

    @permission_type(PermissionType.ADMIN)
    @anam.command("migrate")
    async def migrate(
        self, event: AstrMessageEvent, mode: str = "preview"
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Migrate data from the legacy LivingMemory plugin

        Args:
            mode: "preview" (default) to rehearse, "exec" to migrate, "force" to overwrite
        """
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return

        async for message in self.command_handler.handle_migrate(event, mode=mode):
            yield message

    @permission_type(PermissionType.ADMIN)
    @anam.command("migrate-verify")
    async def migrate_verify(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Verify migrated data against the legacy plugin directory"""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return

        async for message in self.command_handler.handle_migrate_verify(event):
            yield message

    @permission_type(PermissionType.ADMIN)
    @anam.command("migrate-scope")
    async def migrate_scope(self, event: AstrMessageEvent, source: str, target: str,
                            mode: str = "preview", fingerprint: str = "", persona: str = ""):
        """[Admin] Preview, back up and explicitly migrate a memory scope."""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return
        async for result in self.command_handler.handle_migrate_scope(event, source, target, mode, fingerprint, persona):
            yield result

    @permission_type(PermissionType.ADMIN)
    @anam.command("vacuum")
    async def vacuum(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Compact the database and reclaim disk space"""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return

        async for message in self.command_handler.handle_vacuum(event):
            yield message

    @permission_type(PermissionType.ADMIN)
    @anam.command("identity")
    async def identity(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Inspect name anchoring, identity guard and Bot attribution"""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return

        async for message in self.command_handler.handle_identity(event):
            yield message

    @permission_type(PermissionType.ADMIN)
    @anam.command("fix-identity")
    async def fix_identity(
        self,
        event: AstrMessageEvent,
        mode: str = "preview",
        platform: str = "",
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Re-attribute assistant messages filed under the wrong account"""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return

        async for message in self.command_handler.handle_fix_identity(
            event, mode, platform
        ):
            yield message

    @permission_type(PermissionType.ADMIN)
    @anam.command("help")
    async def help(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """[Admin] Show help information"""
        ready, message = await self._ensure_plugin_ready()
        if not ready:
            yield event.plain_result(message)
            return

        if not self.command_handler:
            yield event.plain_result(self._command_handler_not_ready_message())
            return

        async for message in self.command_handler.handle_help(event):
            yield message

    # ==================== 生命周期管理 ====================

    async def terminate(self):
        """Cleanup logic when plugin stops"""
        logger.info("Anamnesis 插件正在停止...")
        self._terminating = True
        read_service = getattr(self, "plugin_read_service", None)
        if read_service is not None:
            await read_service.shutdown()
        if get_active_plugin() is self:
            set_active_plugin(None)

        # 取消所有后台任务
        if self._background_tasks:
            logger.info(f"正在取消 {len(self._background_tasks)} 个后台任务...")
            for task in self._background_tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*self._background_tasks, return_exceptions=True)
            self._background_tasks.clear()

        # 停止初始化后台任务（如Provider重试）
        await self.initializer.stop_background_tasks()

        # 通知EventHandler停止（如果有正在运行的存储任务）
        if self.event_handler:
            await self.event_handler.shutdown()

        # 停止衰减调度器
        await self.initializer.stop_scheduler()

        # 先停止记忆写入并落盘；画像清理仍需要会话数据库。
        await self.initializer.shutdown_index_persisters()

        # 关闭 ConversationManager
        if (
            self.initializer.conversation_manager
            and self.initializer.conversation_manager.store
        ):
            await self.initializer.conversation_manager.store.close()
            logger.info("ConversationManager 已关闭")

        # 关闭 MemoryEngine
        if self.initializer.memory_engine:
            await self.initializer.memory_engine.close()
            logger.info("MemoryEngine 已关闭")

        # 关闭 FaissVecDB
        if self.initializer.db:
            await self.initializer.db.close()
            logger.info("FaissVecDB 已关闭")

        logger.info("Anamnesis 插件已成功停止。")
