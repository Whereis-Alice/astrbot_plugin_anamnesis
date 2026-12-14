"""
Tests for config manager and validator behavior.
"""

from unittest.mock import patch

from astrbot_plugin_anamnesis.core.base.config_manager import ConfigManager
from astrbot_plugin_anamnesis.core.base.config_validator import validate_config


def test_config_manager_loads_defaults() -> None:
    manager = ConfigManager()
    config = manager.get_all()

    assert isinstance(config, dict)
    assert "sparse_retriever" not in config
    assert "dense_retriever" not in config
    assert manager.get("recall_engine.top_k") == 5
    assert manager.get("recall_engine.search_timeout_seconds") == 5.0
    assert manager.get("storage_maintenance.sqlite_busy_timeout_seconds") == 30.0
    assert manager.get("storage_maintenance.sqlite_lock_retries") == 4
    assert manager.get("storage_maintenance.sqlite_lock_retry_delay_seconds") == 0.1
    assert manager.get("recall_engine.min_importance_for_retrieval") == 0.0
    assert manager.get("recall_engine.min_similarity_for_retrieval") == 0.0
    assert manager.get("recall_engine.recent_memory_count") == 2
    assert manager.get("recall_engine.memory_type_filter") == "all"
    assert manager.get("recall_engine.recent_context_max_age_seconds") == 7200
    assert manager.get("fusion_strategy.rrf_k") == 60
    assert manager.get("session_manager.max_sessions") == 100
    assert manager.get("session_manager.max_messages_per_session") == 1000
    assert manager.get("session_manager.cleanup_batch_size") == 50
    assert manager.get("reflection_engine.save_original_conversation") is None


def test_config_manager_supports_nested_get_and_default() -> None:
    manager = ConfigManager({"recall_engine": {"top_k": 9}})

    assert manager.get("recall_engine.top_k") == 9
    assert manager.get("recall_engine.unknown", "fallback") == "fallback"
    assert manager.get("missing.path", 123) == 123


def test_nested_idle_summary_values_are_normalized_independently() -> None:
    manager = ConfigManager({
        "reflection_engine": {
            "summary_trigger_rounds": 7,
            "idle_summary": {"enabled": "broken", "idle_minutes": 999999},
        }
    })

    assert manager.get("reflection_engine.summary_trigger_rounds") == 7
    assert manager.get("reflection_engine.idle_summary.enabled") is False
    assert manager.get("reflection_engine.idle_summary.idle_minutes") == 10080


def test_broken_nested_object_and_session_rules_do_not_reset_other_settings() -> None:
    manager = ConfigManager({
        "recall_engine": {"top_k": 8},
        "reflection_engine": {"idle_summary": "broken", "summary_trigger_rounds": 6},
        "session_policy": {"overrides": [
            {"session_id": "bad", "settings": {"recall_engine.followup_enabled": True}},
            {"session_id": "aiocqhttp:GroupMessage:123", "settings": {
                "recall_engine.followup_enabled": True}},
        ]},
    })

    assert manager.get("recall_engine.top_k") == 8
    assert manager.get("reflection_engine.summary_trigger_rounds") == 6
    assert manager.get("reflection_engine.idle_summary.enabled") is False
    assert len(manager.get("session_policy.overrides")) == 1


def test_session_config_view_only_applies_exact_allowed_override() -> None:
    manager = ConfigManager({
        "recall_engine": {"followup_enabled": False, "top_k": 8},
        "session_policy": {"overrides": [{
            "session_id": "aiocqhttp:GroupMessage:123",
            "settings": {"recall_engine.followup_enabled": True},
        }]},
    })

    scoped = manager.for_session("aiocqhttp:GroupMessage:123")
    other = manager.for_session("aiocqhttp:GroupMessage:456")
    assert scoped.get("recall_engine.followup_enabled") is True
    assert other.get("recall_engine.followup_enabled") is False
    assert scoped.get("recall_engine.top_k") == 8
    assert manager.get("recall_engine.followup_enabled") is False


def test_config_manager_exposes_search_timeout_seconds() -> None:
    manager = ConfigManager(
        {"recall_engine": {"search_timeout_seconds": 12.5}}
    )

    assert manager.get("recall_engine.search_timeout_seconds") == 12.5


def test_search_timeout_seconds_is_clamped_and_invalid_values_fall_back() -> None:
    manager = ConfigManager(
        {"recall_engine": {"search_timeout_seconds": 9999}}
    )
    assert manager.get("recall_engine.search_timeout_seconds") == 600.0

    invalid = ConfigManager(
        {"recall_engine": {"search_timeout_seconds": "not-a-number"}}
    )
    assert invalid.get("recall_engine.search_timeout_seconds") == 5.0

    non_finite = ConfigManager(
        {
            "recall_engine": {
                "search_timeout_seconds": "nan",
                "top_k": 9,
            }
        }
    )
    # A malformed float must only reset this field, not discard unrelated
    # user settings while validating the complete configuration.
    assert non_finite.get("recall_engine.search_timeout_seconds") == 5.0
    assert non_finite.get("recall_engine.top_k") == 9


def test_sqlite_lock_settings_are_normalized_individually() -> None:
    manager = ConfigManager(
        {
            "storage_maintenance": {
                "sqlite_busy_timeout_seconds": 9999,
                "sqlite_lock_retries": -4,
                "sqlite_lock_retry_delay_seconds": "invalid",
            }
        }
    )

    assert manager.get("storage_maintenance.sqlite_busy_timeout_seconds") == 300.0
    assert manager.get("storage_maintenance.sqlite_lock_retries") == 0
    assert manager.get("storage_maintenance.sqlite_lock_retry_delay_seconds") == 0.1


def test_config_manager_sections_and_properties() -> None:
    manager = ConfigManager({"provider_settings": {"llm_provider_id": "x"}})

    assert manager.get_section("provider_settings")["llm_provider_id"] == "x"
    assert isinstance(manager.provider_settings, dict)
    assert isinstance(manager.session_manager, dict)
    assert isinstance(manager.recall_engine, dict)
    assert isinstance(manager.reflection_engine, dict)
    assert isinstance(manager.filtering_settings, dict)


def test_invalid_user_config_corrected_per_item() -> None:
    # 非法类型不再触发整包回退，而是回退该字段默认值并告警。
    with patch(
        "astrbot_plugin_anamnesis.core.base.config_manager.logger.warning"
    ) as warning:
        manager = ConfigManager({"recall_engine": {"top_k": "invalid"}})

    assert manager.get("recall_engine.top_k") == 5
    assert manager.get("recall_engine.max_k") == 10
    call_messages = [str(call.args[0]) for call in warning.call_args_list]
    assert any("配置项已自动修正" in msg for msg in call_messages)
    assert not any("已降级为默认配置" in msg for msg in call_messages)


def test_out_of_range_config_is_clamped_per_item() -> None:
    manager = ConfigManager(
        {
            "recall_engine": {"top_k": 60, "max_k": 0},
            "session_manager": {"max_sessions": 7, "session_ttl": 30},
            "backup_settings": {"keep_days": 9999},
        }
    )

    # 越界值被截断到最近边界
    assert manager.get("recall_engine.top_k") == 50
    assert manager.get("recall_engine.max_k") == 1
    assert manager.get("session_manager.session_ttl") == 60
    assert manager.get("backup_settings.keep_days") == 365
    # 有效值保持不变，且其余配置节不再被默认化
    assert manager.get("session_manager.max_sessions") == 7
    assert manager.get("fusion_strategy.rrf_k") == 60
    assert manager.get("graph_memory.enabled") is True


def test_pattern_violation_resets_that_field_default() -> None:
    manager = ConfigManager(
        {"recall_engine": {"memory_type_filter": "unknown", "top_k": 8}}
    )

    assert manager.get("recall_engine.memory_type_filter") == "all"
    assert manager.get("recall_engine.top_k") == 8


def test_structural_broken_section_resets_only_that_section() -> None:
    manager = ConfigManager(
        {"session_manager": "broken", "recall_engine": {"top_k": 8}}
    )

    assert manager.get("session_manager.max_sessions") == 100
    assert manager.get("session_manager.session_ttl") == 3600
    assert manager.get("recall_engine.top_k") == 8
    assert manager.get("recall_engine.importance_weight") == 1.0


def test_normalize_preserves_extra_and_backup_section() -> None:
    manager = ConfigManager(
        {
            "bot_language": "en",
            "backup_settings": {"enabled": True, "keep_days": 7},
        }
    )

    assert manager.get("bot_language") == "en"
    assert manager.get("backup_settings.enabled") is True
    assert manager.get("backup_settings.keep_days") == 7


def test_bool_string_coerced() -> None:
    manager = ConfigManager(
        {
            "recall_engine": {
                "fallback_to_vector": "false",
                "search_cache_enabled": 1,
            }
        }
    )

    assert manager.get("recall_engine.fallback_to_vector") is False
    assert manager.get("recall_engine.search_cache_enabled") is True


def test_validate_config_accepts_merged_model_shape() -> None:
    config = validate_config(
        {
            "recall_engine": {"top_k": 8},
            "reflection_engine": {"summary_trigger_rounds": 4},
        }
    )

    assert config.recall_engine.top_k == 8
    assert config.reflection_engine.summary_trigger_rounds == 4


def test_validate_config_accepts_retrieval_importance_threshold() -> None:
    config = validate_config(
        {"recall_engine": {"min_importance_for_retrieval": 0.65}}
    )

    assert config.recall_engine.min_importance_for_retrieval == 0.65


def test_validate_config_accepts_retrieval_memory_policies() -> None:
    config = validate_config(
        {
            "recall_engine": {
                "min_similarity_for_retrieval": 0.72,
                "recent_memory_count": 3,
                "recent_memory_max_age_hours": 48,
                "memory_type_filter": "event_only",
            },
            "reflection_engine": {"include_source_time_tags": False},
            "forgetting_agent": {"auto_archived_enabled": True},
            "importance_decay": {"protected_importance_threshold": 0.85},
        }
    )

    assert config.recall_engine.min_similarity_for_retrieval == 0.72
    assert config.recall_engine.recent_memory_count == 3
    assert config.recall_engine.memory_type_filter == "event_only"
    assert config.reflection_engine.include_source_time_tags is False
    assert config.forgetting_agent.auto_archived_enabled is True
    assert config.importance_decay.protected_importance_threshold == 0.85


def test_validate_config_accepts_recent_context_max_age() -> None:
    config = validate_config(
        {"recall_engine": {"recent_context_max_age_seconds": 3600}}
    )

    assert config.recall_engine.recent_context_max_age_seconds == 3600


def test_config_manager_graph_memory_property() -> None:
    manager = ConfigManager(
        {
            "graph_memory": {
                "enabled": False,
                "graph_route_weight": 0.35,
            }
        }
    )

    assert isinstance(manager.graph_memory, dict)
    assert manager.graph_memory["enabled"] is False
    assert manager.get("graph_memory.graph_route_weight") == 0.35
    assert manager.get("graph_memory.document_route_weight") == 0.65
