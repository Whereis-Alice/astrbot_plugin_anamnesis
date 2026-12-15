"""
配置管理器
集中管理插件配置的加载、验证、修正和访问
"""

import threading
from copy import deepcopy
from typing import Any

from astrbot.api import logger

from .config_validator import (
    get_default_config,
    merge_config_with_defaults,
    normalize_config,
    validate_config,
)
from .exceptions import ConfigurationError


class SessionConfigView:
    """Look up one exact origin; global configuration is never mutated."""

    def __init__(self, manager, session_id: str):
        self.manager = manager
        self.session_id = session_id

    def get(self, key: str, default=None):
        from .config_validator import SESSION_OVERRIDE_PATHS

        if key in SESSION_OVERRIDE_PATHS:
            for rule in self.manager.get("session_policy.overrides", []):
                if rule["session_id"] == self.session_id and key in rule["settings"]:
                    return rule["settings"][key]
        return deepcopy(self.manager.get(key, default))

    def get_section(self, section: str) -> dict:
        from .config_validator import SESSION_OVERRIDE_PATHS

        result = deepcopy(self.manager.get_section(section))
        for path in SESSION_OVERRIDE_PATHS:
            if not path.startswith(section + "."):
                continue
            parts = path.split(".")[1:]
            target = result
            for part in parts[:-1]:
                target = target.setdefault(part, {})
            target[parts[-1]] = self.get(path)
        return result


class ConfigManager:
    """配置管理器"""

    def __init__(self, user_config: dict[str, Any] | None = None):
        """
        初始化配置管理器

        Args:
            user_config: 用户提供的配置字典
        """
        self._raw_config = user_config if user_config is not None else {}
        self._config: dict[str, Any] = {}
        self._config_obj = None
        self._pending_config: dict[str, Any] | None = None
        self._settings_lock = threading.Lock()
        self._load_config()

    def _load_config(self) -> None:
        """加载、修正并验证配置"""
        corrections: list[dict[str, Any]] = []
        try:
            # 合并默认配置
            merged_config = merge_config_with_defaults(self._raw_config)
            # 逐项修正超出允许范围的值（AstrBot 保存时只校验类型不校验范围）
            merged_config, corrections = normalize_config(merged_config)
            # 验证配置
            self._config_obj = validate_config(merged_config)
            self._config = self._config_obj.model_dump()
        except Exception:
            logger.warning("配置验证失败，已降级为默认配置", exc_info=True)
            # 配置验证失败，使用默认配置
            try:
                self._config = get_default_config()
                self._config_obj = validate_config(self._config)
            except Exception as e2:
                raise ConfigurationError(f"加载默认配置失败: {e2}") from e2

        if corrections:
            for item in corrections:
                logger.warning(
                    "配置项已自动修正 %s: %r -> %r (%s)",
                    item["path"],
                    item["old"],
                    item["new"],
                    item.get("reason", ""),
                )
            self._persist_normalized_config(corrections)

    def _persist_normalized_config(self, corrections: list[dict[str, Any]]) -> None:
        """把修正后的值写回 AstrBot 配置，使配置页显示修正后的数值。"""
        save_config = getattr(self._raw_config, "save_config", None)
        if not callable(save_config) or not isinstance(self._raw_config, dict):
            return
        try:
            for item in corrections:
                parts = item["path"].split(".")
                target: dict[str, Any] = self._raw_config
                for part in parts[:-1]:
                    child = target.get(part)
                    if not isinstance(child, dict):
                        break
                    target = child
                else:
                    target[parts[-1]] = item["new"]
            save_config()
            logger.info("已把 %d 项配置修正写回配置文件", len(corrections))
        except Exception as exc:
            logger.warning("配置修正写回失败，仅保留内存内修正: %s", exc)

    def get(self, key: str, default: Any = None) -> Any:
        """
        获取配置项

        Args:
            key: 配置键，支持点号分隔的嵌套键（如 "provider_settings.llm_provider_id"）
            default: 默认值

        Returns:
            配置值
        """
        keys = key.split(".")
        value = self._config

        for k in keys:
            if isinstance(value, dict):
                value = value.get(k)
                if value is None:
                    return default
            else:
                return default

        return value if value is not None else default

    def get_section(self, section: str) -> dict[str, Any]:
        """
        获取配置节

        Args:
            section: 配置节名称

        Returns:
            配置节字典
        """
        return self._config.get(section, {})

    def for_session(self, session_id: str):
        """Return an immutable scoped view of explicitly overridable settings."""
        return SessionConfigView(self, session_id)

    def get_all(self) -> dict[str, Any]:
        """获取所有配置"""
        return self._config.copy()

    def get_saved_settings(self) -> dict[str, Any]:
        """Settings UI reads saved values; active components change only on reload."""
        return deepcopy(self._pending_config or self._config)

    def save_settings(self, updates: dict[str, Any], allowed_paths: set[str]) -> dict:
        """Validate and persist a complete candidate without partially hot-reloading."""
        if not isinstance(updates, dict) or not updates:
            raise ConfigurationError("没有可保存的配置项")
        unknown = set(updates) - allowed_paths
        if unknown:
            raise ConfigurationError("未知或不可修改的配置项: " + ", ".join(sorted(unknown)))
        with self._settings_lock:
            candidate = self.get_saved_settings()
            for path, value in updates.items():
                parts = path.split(".")
                target = candidate
                for part in parts[:-1]:
                    child = target.get(part)
                    if not isinstance(child, dict):
                        raise ConfigurationError(f"配置路径无效: {path}")
                    target = child
                target[parts[-1]] = deepcopy(value)
            validate_config(candidate)  # Editor rejects invalid values before normalization.
            normalized, corrections = normalize_config(candidate)
            validated = validate_config(normalized).model_dump()
            raw_before = deepcopy(dict(self._raw_config))
            try:
                # Preserve host extensions and untouched branches, including offline
                # provider IDs that the current plugin version does not recognize.
                for path in updates:
                    *parents, key = path.split(".")
                    target, source = self._raw_config, validated
                    for part in parents:
                        if not isinstance(target.get(part), dict):
                            target[part] = {}
                        target, source = target[part], source[part]
                    target[key] = deepcopy(source[key])
                save = getattr(self._raw_config, "save_config", None)
                if callable(save):
                    save()
            except BaseException:
                self._raw_config.clear()
                self._raw_config.update(raw_before)
                raise
            self._pending_config = validated
            return {
                "config": deepcopy(validated),
                "changed_paths": sorted(updates),
                "corrections": corrections,
                "reload_required": True,
            }

    @property
    def provider_settings(self) -> dict[str, Any]:
        """Provider设置"""
        return self.get_section("provider_settings")

    @property
    def session_manager(self) -> dict[str, Any]:
        """会话管理器配置"""
        return self.get_section("session_manager")

    @property
    def recall_engine(self) -> dict[str, Any]:
        """召回引擎配置"""
        return self.get_section("recall_engine")

    @property
    def reflection_engine(self) -> dict[str, Any]:
        """反思引擎配置"""
        return self.get_section("reflection_engine")

    @property
    def filtering_settings(self) -> dict[str, Any]:
        """过滤设置"""
        return self.get_section("filtering_settings")

    @property
    def graph_memory(self) -> dict[str, Any]:
        """Graph-memory settings."""
        return self.get_section("graph_memory")
