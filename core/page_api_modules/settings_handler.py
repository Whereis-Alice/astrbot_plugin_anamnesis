"""Schema-backed configuration editor; saving never partially reloads runtime."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from astrbot.api import logger
from quart import request

from ..settings_catalog import COMMON_SETTINGS


class SettingsHandler:
    def __init__(self, utils, plugin=None) -> None:
        self.plugin = plugin
        self.utils = utils
        self.root = Path(__file__).resolve().parents[2]

    @staticmethod
    def _lookup(data, path, default=None):
        for part in path.split("."):
            if not isinstance(data, dict):
                return default
            data = data.get(part)
        return data if data is not None else default

    def _schema(self):
        return json.loads((self.root / "_conf_schema.json").read_text(encoding="utf-8"))

    def _locale(self, language):
        name = {"en": "en-US", "en-US": "en-US", "ru": "ru-RU", "ru-RU": "ru-RU"}.get(language)
        if not name:
            return {}
        try:
            data = json.loads((self.root / ".astrbot-plugin" / "i18n" / (name + ".json")).read_text(encoding="utf-8"))
            return data.get("config", data)
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _project(config: dict, fields: dict) -> dict:
        """Only return editor fields, even when the host keeps extra settings."""
        result = {}
        for path, field in fields.items():
            parts = path.split(".")
            target = result
            for key in parts[:-1]:
                target = target.setdefault(key, {})
            target[parts[-1]] = SettingsHandler._lookup(config, path, field["default"])
        return result

    def _provider_choices(self, data: dict) -> None:
        context = getattr(self.plugin, "context", None)
        methods = {
            "provider_settings.embedding_provider_id": "get_all_embedding_providers",
            "provider_settings.llm_provider_id": "get_all_providers",
        }
        for section in data["sections"]:
            if section["key"] != "provider_settings":
                continue
            for field in section["fields"]:
                path = field["path"]
                if path not in methods:
                    continue
                getter = getattr(context, methods[path], None)
                if not callable(getter):
                    continue
                try:
                    ids = [provider.meta().id for provider in getter()]
                except Exception:
                    logger.debug("无法获取可用模型，保留手动输入模式")
                    continue
                # A datalist suggests live IDs while preserving manually set and offline IDs.
                field["suggestions"] = list(dict.fromkeys(
                    item for item in ids if isinstance(item, str) and item
                ))

    @staticmethod
    def _validate_input(updates: dict, fields: dict) -> None:
        types = {"int": (int,), "float": (int, float), "bool": (bool,),
                 "string": (str,), "text": (str,), "list": (list,)}
        for path, value in updates.items():
            field = fields.get(path)
            if not field:
                raise ValueError(f"未知或不可修改的配置项: {path}")
            if type(value) not in types[field["type"]]:
                raise ValueError(f"{path} 需要 {field['type']} 类型")
            if field.get("options") and value not in field["options"]:
                raise ValueError(f"{path} 选项无效")

    def describe(self, config_manager, language: str = "zh") -> dict[str, Any]:
        schema = self._schema()
        locale = self._locale(language)
        config = config_manager.get_saved_settings()
        sections = []

        def flatten(items, prefix):
            fields = []
            for key, meta in items.items():
                if not isinstance(meta, dict):
                    continue
                path = f"{prefix}.{key}" if prefix else key
                if meta.get("type") == "object":
                    fields.extend(flatten(meta.get("items", {}), path))
                    continue
                if meta.get("type") not in {"bool", "int", "float", "string", "text", "list"}:
                    continue
                translated = self._lookup(locale, path, {})
                field = {
                    "path": path,
                    "label": translated.get("description", meta.get("description", key)),
                    "hint": translated.get("hint", meta.get("hint", "")),
                    "type": meta["type"],
                    "default": meta.get("default"),
                    "value": self._lookup(config, path, meta.get("default")),
                    "common": path in COMMON_SETTINGS,
                }
                options = meta.get("options")
                if isinstance(options, list):
                    field["options"] = options
                    labels = translated.get("labels")
                    field["option_labels"] = labels if isinstance(labels, list) else options
                field.update({k: v for k, v in meta.get("slider", {}).items() if k in {"min", "max", "step"}})
                fields.append(field)
            return fields

        for key, meta in schema.items():
            if not isinstance(meta, dict):
                continue
            translated = locale.get(key, {})
            fields = flatten(meta.get("items", {}), key) if meta.get("type") == "object" else flatten({key: meta}, "")
            if fields:
                sections.append({
                    "key": key,
                    "title": translated.get("description", meta.get("description", key)),
                    "hint": translated.get("hint", meta.get("hint", "")),
                    "fields": fields,
                })
        fields = {f["path"]: f for section in sections for f in section["fields"]}
        return {"sections": sections, "config": self._project(config, fields), "reload_required": True}

    async def get_config(self, config_manager) -> dict[str, Any]:
        try:
            language = request.args.get("lang", "zh")
            data = await asyncio.to_thread(self.describe, config_manager, language)
            self._provider_choices(data)
            return self.utils.ok(data)
        except Exception:
            logger.exception("读取配置页面失败")
            return self.utils.error("读取配置失败，请查看插件日志")

    async def update_config(self, config_manager) -> dict[str, Any]:
        payload = await request.get_json(silent=True)
        if not isinstance(payload, dict) or not isinstance(payload.get("updates"), dict):
            return self.utils.error("必须提供 updates 配置对象")
        try:
            data = await asyncio.to_thread(self.describe, config_manager)
            fields = {f["path"]: f for section in data["sections"] for f in section["fields"]}
            self._validate_input(payload["updates"], fields)
            result = await asyncio.to_thread(config_manager.save_settings, payload["updates"], set(fields))
            result["config"] = self._project(result["config"], fields)
            return self.utils.ok(result)
        except Exception as error:
            logger.warning("保存插件配置失败: %s", error)
            return self.utils.error(str(error))
