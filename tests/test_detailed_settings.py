"""Regression checks for the schema-backed plugin Pages editor."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from astrbot_plugin_anamnesis.core.base.config_manager import ConfigManager
from astrbot_plugin_anamnesis.core.page_api_modules import settings_handler
from astrbot_plugin_anamnesis.core.page_api_modules.settings_handler import SettingsHandler
from astrbot_plugin_anamnesis.core.settings_catalog import COMMON_SETTINGS


def _fields(data):
    return {field["path"]: field for section in data["sections"] for field in section["fields"]}


def test_every_leaf_is_editable_and_defaults_match_runtime():
    handler = SettingsHandler(None)

    def paths(schema, prefix=""):
        for key, meta in schema.items():
            path = prefix + key
            if "items" in meta:
                yield from paths(meta["items"], path + ".")
            else:
                yield path

    fields = _fields(handler.describe(ConfigManager()))
    assert set(fields) == set(paths(handler._schema()))
    assert {key for key, field in fields.items() if field["common"]} == COMMON_SETTINGS
    assert all(field["value"] == field["default"] for field in fields.values())
    assert fields["reflection_engine.idle_summary.enabled"]["common"]
    assert not fields["session_policy.overrides"]["common"]


@pytest.mark.parametrize("ids", [[""], ["a", "a"], [" x"], ["a", "b", "c", "d"], [1]])
def test_invalid_fallback_config_does_not_reset_other_settings(ids):
    manager = ConfigManager({
        "recall_engine": {"top_k": 8},
        "provider_settings": {"llm_fallback_provider_ids": ids},
    })
    assert manager.get("provider_settings.llm_fallback_provider_ids") == []
    assert manager.get("recall_engine.top_k") == 8
    key = "provider_settings.llm_fallback_provider_ids"
    with pytest.raises(ValueError):
        manager.save_settings({key: ids}, {key})


@pytest.mark.parametrize(("path", "value"), [
    ("bot_language", "oops"),
    ("recall_engine.top_k", False),
    ("provider_settings.llm_call_timeout_seconds", 1.5),
    ("user_profile.enabled", 1),
    ("unknown.key", True),
])
def test_editor_rejects_type_coercion_and_unknown_options(path, value):
    handler = SettingsHandler(None)
    with pytest.raises(ValueError):
        handler._validate_input({path: value}, _fields(handler.describe(ConfigManager())))


@pytest.mark.asyncio
async def test_settings_api_suggests_live_providers_and_keeps_offline_ids(monkeypatch):
    class HostConfig(dict):
        def save_config(self):
            self.persisted = True

    raw = HostConfig(
        provider_settings={"llm_provider_id": "offline", "extension": "preserve"},
        extension={"private": "hidden"},
    )
    manager = ConfigManager(raw)
    provider = SimpleNamespace(meta=lambda: SimpleNamespace(id="live"))
    utils = SimpleNamespace(ok=lambda data: data)
    plugin = SimpleNamespace(context=SimpleNamespace(get_all_providers=lambda: [provider, provider]))
    handler = SettingsHandler(utils, plugin)
    updates = {
        "provider_settings.llm_fallback_provider_ids": ["second", "last"],
        "provider_settings.llm_call_timeout_seconds": 60,
    }
    request = SimpleNamespace(args={"lang": "ru"}, get_json=AsyncMock(return_value={"updates": updates}))
    monkeypatch.setattr(settings_handler, "request", request)
    data = await handler.get_config(manager)
    model = _fields(data)["provider_settings.llm_provider_id"]
    assert model["suggestions"] == ["live"]
    assert model["value"] == "offline"
    result = await handler.update_config(manager)
    assert raw.persisted
    assert raw["provider_settings"]["extension"] == "preserve"
    assert raw["extension"] == {"private": "hidden"}
    assert "extension" not in result["config"]
    assert "extension" not in data["config"]
    assert manager.get("provider_settings.llm_call_timeout_seconds") == 0
    assert result["config"]["provider_settings"]["llm_call_timeout_seconds"] == 60
    assert ConfigManager(raw).get("provider_settings.llm_fallback_provider_ids") == ["second", "last"]
