"""Small default settings surface shared by native Pages and the host schema."""

COMMON_SETTINGS = {
    "bot_language", "provider_settings.embedding_provider_id", "provider_settings.llm_provider_id",
    "access_control.whitelist_enabled", "access_control.allowed_ids",
    "filtering_settings.memory_scope_mode", "filtering_settings.use_persona_filtering",
    "session_manager.enable_full_group_capture", "recall_engine.top_k",
    "recall_engine.image_caption_recall_enabled", "recall_engine.followup_enabled",
    "reflection_engine.summary_trigger_rounds", "reflection_engine.idle_summary.enabled",
    "reflection_engine.idle_summary.idle_minutes", "user_profile.enabled",
    "agent_tools.enable_recall_tool", "agent_tools.enable_memorize_tool",
    "agent_tools.enable_forget_tool", "graph_memory.enabled", "backup_settings.enabled",
}
