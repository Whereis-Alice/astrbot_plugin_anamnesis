"""Authenticated runtime diagnostics, summaries and optional read grants."""

from __future__ import annotations

from astrbot.api import logger
from quart import request


class RuntimePageMixin:
    def register_runtime_routes(self):
        routes = {
            "runtime/status": ("GET", "status"),
            "runtime/summary": ("POST", "summary"),
            "runtime/summary/status": ("GET", "summary_status"),
            "runtime/traces": ("GET", "traces"),
            "runtime/grants": ("POST", "grant"),
            "runtime/grants/revoke": ("POST", "revoke"),
        }
        for path, (method, action) in routes.items():
            async def endpoint(action=action):
                return await self.runtime_request(action)
            endpoint.__name__ = "anam_runtime_" + action
            self.plugin.context.register_web_api(
                "/astrbot_plugin_anamnesis/page/" + path,
                endpoint,
                [method],
                "Anamnesis runtime administration",
            )

    @staticmethod
    def _optional_query_text(key: str, *, max_length: int) -> str | None:
        value = request.args.get(key)
        if value is None or value == "":
            return None
        if len(value) > max_length or value != value.strip():
            raise ValueError(f"{key} 参数无效")
        return value

    async def _runtime_payload(self) -> dict:
        if request.method != "POST":
            return {}
        payload = await request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise TypeError("参数必须为 JSON 对象")
        return payload

    async def _runtime_status(self, handler, runtime, read_service) -> dict:
        result = {"summary_jobs": [], "recall_traces": []}
        try:
            result["summary_jobs"] = runtime.summary_status()
        except Exception:  # noqa: BLE001 - status must preserve independent subsystems.
            logger.exception("总结任务状态读取失败")
            result["summary_error"] = "总结任务状态暂时不可用"
        try:
            recall = getattr(handler, "_memory_recall", None)
            if recall is not None:
                result["recall_traces"] = recall.get_recall_traces(limit=50)
        except Exception:  # noqa: BLE001 - status must preserve independent subsystems.
            logger.exception("记忆召回追踪读取失败")
            result["recall_error"] = "记忆召回追踪暂时不可用"
        context_service = getattr(self.plugin.context, "service", None)
        available = callable(getattr(context_service, "provide", None))
        configured = bool(self.plugin.config_manager.get("plugin_service.enabled", False))
        registered = bool(getattr(read_service, "registered", False))
        service = {
            "available": available,
            "enabled": configured,
            "registered": registered,
            "grants": [],
        }
        if available and configured and registered:
            try:
                grants = await read_service.list_grants()
                if isinstance(grants, list):
                    allowed = {"id", "origin", "persona_id", "background", "label", "created_at", "expires_at"}
                    service["grants"] = [
                        {key: value for key, value in grant.items() if key in allowed}
                        for grant in grants
                        if isinstance(grant, dict)
                    ]
            except Exception:  # noqa: BLE001 - optional grant storage must not hide diagnostics.
                # A damaged optional grant file must not hide core runtime diagnostics.
                logger.exception("只读服务授权列表加载失败")
                service["error"] = "授权列表不可用，请检查授权存储文件"
        result["service"] = service
        return result

    async def runtime_request(self, action):
        _, error = await self._ensure_plugin_ready()
        if error:
            return error
        try:
            handler = self.plugin.event_handler
            runtime = handler.summary_runtime
            read_service = self.plugin.plugin_read_service
            payload = await self._runtime_payload()
            session = self._optional_query_text("session_id", max_length=512)

            if action == "status":
                result = await self._runtime_status(handler, runtime, read_service)
            elif action == "summary":
                session_id = payload.get("session_id")
                if not isinstance(session_id, str) or not session_id or len(session_id) > 512 or session_id != session_id.strip():
                    raise ValueError("必须指定有效的来源会话 ID")
                message_count = payload.get("message_count")
                if message_count is not None and (type(message_count) is not int or not 2 <= message_count <= 10000):
                    raise ValueError("消息数必须为 2–10000 的整数")
                result = await runtime.request_summary(session_id, message_count)
            elif action == "summary_status":
                operation_id = self._optional_query_text("operation_id", max_length=128)
                if not operation_id:
                    raise ValueError("必须指定总结任务 ID")
                result = runtime.summary_status(operation_id, session_id=session)
            elif action == "traces":
                raw_limit = request.args.get("limit", "50")
                if not raw_limit.isascii() or not raw_limit.isdecimal():
                    raise ValueError("追踪条数应为 1–500")
                limit = int(raw_limit)
                if not 1 <= limit <= 500:
                    raise ValueError("追踪条数应为 1–500")
                recall = handler._memory_recall
                if request.args.get("details") == "1":
                    result = recall._recall_runtime.trace_overview(session, limit)
                else:
                    result = recall.get_recall_traces(session, limit)
            elif action == "grant":
                origin = payload.get("origin")
                persona_id = payload.get("persona_id")
                label = payload.get("label", "")
                lifetime_days = payload.get("lifetime_days", 30)
                background = payload.get("background", False)
                if (
                    not isinstance(origin, str)
                    or not origin
                    or len(origin) > 512
                    or origin != origin.strip()
                    or len(origin.split(":")) < 3
                    or any(character in origin for character in "*?\r\n")
                ):
                    raise ValueError("授权必须指定完整来源会话 ID")
                if (
                    not isinstance(persona_id, str)
                    or not persona_id.strip()
                    or persona_id != persona_id.strip()
                    or len(persona_id) > 200
                    or persona_id == "[%None]"
                ):
                    raise ValueError("授权必须绑定一个明确的人格 ID")
                if not isinstance(label, str) or len(label) > 100:
                    raise ValueError("授权备注最多 100 个字符")
                if type(lifetime_days) is not int or not 1 <= lifetime_days <= 365:
                    raise ValueError("授权有效期应为 1–365 天")
                if type(background) is not bool:
                    raise ValueError("后台读取选项必须为布尔值")
                result = await read_service.issue(
                    origin,
                    persona_id,
                    label=label,
                    lifetime_days=lifetime_days,
                    background=background,
                )
            elif action == "revoke":
                grant_id = payload.get("grant_id")
                if not isinstance(grant_id, str) or not grant_id or grant_id != grant_id.strip() or len(grant_id) > 128:
                    raise ValueError("必须指定有效的授权 ID")
                result = await read_service.revoke(grant_id)
            else:
                raise ValueError("未知操作")
            return self.utils.ok(result)
        except (TypeError, ValueError, PermissionError) as exc:
            return self.utils.error(str(exc))
        except Exception:  # noqa: BLE001 - do not leak host or storage internals to Pages.
            logger.exception("运行时管理操作失败")
            return self.utils.error("操作失败，请查看插件日志")
