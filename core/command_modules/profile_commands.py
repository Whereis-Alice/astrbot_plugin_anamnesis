"""用户档案相关命令处理 Mixin。"""

from collections.abc import AsyncGenerator

from astrbot.api.event import AstrMessageEvent, MessageEventResult

from ..i18n_backend import t
from ..memory_scope import is_event_memory_allowed


class ProfileCommandsMixin:
    """/anam profile 与 /anam profile-clear 命令处理。"""

    async def handle_profile(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """查看当前用户的长期档案。"""
        if not is_event_memory_allowed(self.config_manager, event):
            yield event.plain_result(t("profile.no_permission"))
            return
        if self.user_profile_manager is None:
            yield event.plain_result(t("profile.not_ready"))
            return
        facts = await self.user_profile_manager.get_profile(event)
        if not facts:
            yield event.plain_result(t("profile.empty"))
            return
        lines = [t("profile.header")]
        lines.extend(
            t(
                "profile.item",
                key=fact["profile_key"],
                category=fact["category"],
                value=fact["value"],
            )
            for fact in facts
        )
        yield event.plain_result("\n".join(lines))

    async def handle_profile_clear(
        self, event: AstrMessageEvent, key: str = ""
    ) -> AsyncGenerator[MessageEventResult, None]:
        """删除当前用户指定键或全部档案条目。"""
        if not is_event_memory_allowed(self.config_manager, event):
            yield event.plain_result(t("profile.no_permission"))
            return
        if self.user_profile_manager is None:
            yield event.plain_result(t("profile.not_ready"))
            return
        count = await self.user_profile_manager.delete_profile(event, key or None)
        yield event.plain_result(t("profile.cleared", count=count))
