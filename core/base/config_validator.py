"""
config_validator.py - 配置验证模块
提供配置验证、默认值管理和逐项配置修正功能。
"""

import math
import re
from copy import deepcopy
from typing import Any

from astrbot.api import logger
from pydantic import BaseModel, Field, ValidationError, model_validator


class SessionManagerConfig(BaseModel):
    """会话管理器配置"""

    max_sessions: int = Field(
        default=100, ge=1, le=10000, description="最大会话缓存数量"
    )
    session_ttl: int = Field(
        default=3600, ge=60, le=86400, description="会话生存时间（秒）"
    )
    context_window_size: int = Field(
        default=50, ge=1, le=1000, description="上下文窗口大小"
    )
    enable_full_group_capture: bool = Field(
        default=True, description="是否捕获群聊中的所有消息(包括非@Bot的消息)"
    )
    max_messages_per_session: int = Field(
        default=1000,
        ge=100,
        le=10000,
        description="单会话最大消息数量(超出后自动删除旧消息)",
    )
    cleanup_batch_size: int = Field(
        default=50,
        ge=1,
        le=1000,
        description="历史消息超过上限后每次批量删除的旧已总结消息数",
    )


class RecallEngineConfig(BaseModel):
    """回忆引擎配置"""
    image_caption_recall_enabled: bool = True
    followup_enabled: bool = False
    followup_ttl_seconds: int = Field(default=180, ge=10, le=3600)
    followup_max_turns: int = Field(default=2, ge=1, le=5)
    followup_max_memories: int = Field(default=2, ge=1, le=5)
    trace_enabled: bool = True
    trace_max_entries: int = Field(default=100, ge=10, le=500)
    trace_store_query: bool = False
    embedding_query_prefix: str = Field(default="", max_length=2000)
    embedding_doc_prefix: str = Field(default="", max_length=2000)
    temporal_retrieval_enabled: bool = True
    temporal_candidate_limit: int = Field(default=500, ge=50, le=5000)
    temporal_max_range_days: int = Field(default=3660, ge=1, le=36500)
    temporal_timezone: str = ""

    top_k: int = Field(
        default=5, ge=0, le=50, description="返回记忆数量。设为 0 则跳过自动召回和注入"
    )
    search_timeout_seconds: float = Field(
        default=5.0,
        ge=0.0,
        le=600.0,
        description="自动记忆检索超时时间（秒），设为 0 表示不限时",
    )
    max_query_chars: int = Field(
        default=2000, ge=256, le=32000,
        description="检索查询字符上限，按嵌入模型能力调整；自动召回超长时缩减查询副本",
    )
    injection_max_chars: int = Field(
        default=6000, ge=0, le=100000,
        description="自动召回注入字符预算，0 表示不限；伪工具模式限制结果 JSON",
    )
    injection_entry_max_chars: int = Field(
        default=1200, ge=0, le=20000,
        description="自动召回单条记忆展示字符上限，0 表示不限",
    )
    max_k: int = Field(
        default=10, ge=1, le=50, description="Agent 主动检索时允许的最大返回数量"
    )
    importance_weight: float = Field(
        default=1.0, ge=0.0, le=10.0, description="重要性权重"
    )
    min_importance_for_retrieval: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="召回记忆的最低重要性，0 表示不过滤",
    )
    min_similarity_for_retrieval: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="召回记忆的最低向量相似度，0 表示不过滤",
    )
    recent_memory_count: int = Field(
        default=2, ge=0, le=20, description="每次召回保留的近期记忆数量"
    )
    recent_memory_max_age_hours: int = Field(
        default=72, ge=0, le=8760, description="近期记忆时间窗口，0 表示不限制"
    )
    memory_type_filter: str = Field(
        default="all", pattern="^(all|event_only)$", description="记忆类型过滤模式"
    )
    fallback_to_vector: bool = Field(default=True, description="是否启用向量检索回退")
    rerank_enabled: bool = Field(
        default=False, description="是否启用 Rerank 重排序（需在 AstrBot 中配置 Rerank 提供商）"
    )
    rerank_provider_id: str = Field(
        default="", description="AstrBot 中 Rerank 提供商的 ID，留空则不重排序"
    )
    rerank_candidates: int = Field(
        default=20,
        ge=2,
        le=100,
        description="送入重排序的融合候选数量（越大越准但调用成本越高）",
    )
    injection_method: str = Field(
        default="extra_user_content",
        description=(
            "记忆注入方式: "
            "extra_user_content(推荐，临时消息追加到用户消息末尾，不影响前缀缓存且不污染对话历史), "
            "user_message_before(用户消息前), "
            "user_message_after(用户消息后), "
            "fake_tool_call(伪造工具调用), "
            "fake_tool_call_deepseek_v4(已废弃，自动回退至fake_tool_call), "
            "system_prompt(已废弃，自动回退至extra_user_content)"
        ),
    )
    auto_remove_injected: bool = Field(
        default=True, description="是否自动删除对话历史中已注入的记忆片段"
    )
    inject_with_recent_context: bool = Field(
        default=False,
        description="启用后使用最近2轮对话作为扩展查询关键词，提升检索精准度",
    )
    recent_context_max_age_seconds: int = Field(
        default=7200,
        ge=0,
        le=604800,
        description="扩展召回查询允许使用的历史消息最大时间间隔，0 表示不限制",
    )
    search_cache_enabled: bool = Field(
        default=True, description="是否启用短期检索结果缓存"
    )
    search_cache_ttl_seconds: float = Field(
        default=45.0, ge=0.0, le=600.0, description="检索缓存 TTL 秒数"
    )
    search_cache_max_size: int = Field(
        default=256, ge=0, le=10000, description="检索缓存最大条目数"
    )


    fusion_mode: str = Field(default="rrf", pattern="^(rrf|score)$")
    fusion_bm25_weight: float = Field(default=0.5, ge=0, le=1)
    fusion_agreement_bonus: float = Field(default=0.25, ge=0, le=1)
    recall_candidate_multiplier: int = Field(default=3, ge=1, le=20)
    vector_max_fetch_candidates: int = Field(default=8192, ge=32, le=100000)


class FusionStrategyConfig(BaseModel):
    """结果融合策略配置"""

    rrf_k: int = Field(default=60, ge=1, le=1000, description="RRF参数k")


class IdleSummaryConfig(BaseModel):
    enabled: bool = False
    check_interval_seconds: int = Field(default=60, ge=15, le=3600)
    idle_minutes: int = Field(default=30, ge=1, le=10080)
    min_messages: int = Field(default=4, ge=2, le=1000)
    max_sessions_per_scan: int = Field(default=50, ge=1, le=200)
    max_jobs_per_day: int = Field(default=20, ge=1, le=1000)
    cooldown_minutes: int = Field(default=60, ge=1, le=10080)
    max_messages_per_job: int = Field(default=200, ge=2, le=1000)


class ReflectionEngineConfig(BaseModel):
    """反思引擎配置"""
    idle_summary: IdleSummaryConfig = Field(default_factory=IdleSummaryConfig)

    summary_trigger_rounds: int = Field(
        default=10, ge=1, le=100, description="触发反思的对话轮次"
    )
    include_source_time_tags: bool = Field(
        default=True, description="是否从原始消息时间写入确定性时间标签"
    )
    source_retention_importance_threshold: float = Field(
        default=0.8,
        ge=0.0,
        le=1.0,
        description="保留原始对话的重要性阈值",
    )


    align_webchat_history: bool = Field(default=True)
    split_by_day: bool = Field(default=True)
    idle_gap_minutes: int = Field(default=180, ge=0, le=10080)
    dedup_enabled: bool = Field(default=False)
    dedup_candidate_count: int = Field(default=10, ge=1, le=50)
    dedup_similarity_threshold: float = Field(default=0.97, ge=0.9, le=1)


class AgentToolsConfig(BaseModel):
    """Agent 工具配置"""
    enable_correction_plan_tool: bool = False

    enable_recall_tool: bool = Field(
        default=True, description="是否启用 Agent 主动回忆工具"
    )
    enable_memorize_tool: bool = Field(
        default=False, description="是否启用 Agent 主动记忆写入工具"
    )
    enable_forget_tool: bool = Field(
        default=False, description="是否启用 Agent 删除长期记忆工具"
    )


    agentic_recall_enabled: bool = Field(default=False)
    recall_max_calls: int = Field(default=5, ge=1, le=30)
    recall_budget_seconds: float = Field(default=20, ge=1, le=600)
    recall_output_max_chars: int = Field(default=16000, ge=1000, le=100000)
    recall_candidate_limit: int = Field(default=100, ge=10, le=500)
    forget_mode: str = Field(default="delete", pattern="^(delete|archive|recoverable)$")
    forget_max_per_request: int = Field(default=3, ge=1, le=20)
    forget_cooldown_seconds: float = Field(default=2, ge=0, le=3600)


class UserProfileConfig(BaseModel):
    """Independent per-user fact profile, disabled until explicitly enabled."""

    enabled: bool = Field(default=False, description="是否维护和注入用户个人档案")
    scope_mode: str = Field(
        default="session",
        pattern="^(user|session)$",
        description="档案作用域：user 跨普通会话共享，session 按会话隔离",
    )
    max_items: int = Field(default=40, ge=1, le=200)
    max_injection_chars: int = Field(default=3000, ge=500, le=20000)
    volatile_ttl_days: int = Field(default=7, ge=1, le=3650)
    extraction_max_chars: int = Field(default=12000, ge=1000, le=50000)
    llm_max_retries: int = Field(default=1, ge=0, le=3)
    verify_real_world_facts: bool = Field(
        default=True, description="独立核验本人现实自述，拒绝玩笑、引用和推断"
    )
    verification_timeout: float = Field(
        default=45.0, ge=1.0, le=180.0, description="档案语境核验超时秒数"
    )
    manual_override_enabled: bool = True
    review_changes: bool = True
    history_max_versions: int = Field(default=20, ge=2, le=100)
    evidence_max_sources: int = Field(default=20, ge=1, le=100)


class MemoryAdministrationConfig(BaseModel):
    merge_enabled: bool = True
    recovery_enabled: bool = True
    correction_enabled: bool = True
    import_enabled: bool = True
    evaluation_enabled: bool = True
    episode_enabled: bool = True
    projection_enabled: bool = True
    retention_days: int = Field(default=30, ge=1, le=3650)
    max_records: int = Field(default=500, ge=10, le=10000)
    max_storage_mib: int = Field(default=128, ge=8, le=4096)
    max_snapshot_kib: int = Field(default=1024, ge=64, le=10240)
    max_job_mib: int = Field(default=5, ge=1, le=50)
    import_chunk_chars: int = Field(default=2000, ge=500, le=12000)
    max_import_chunks: int = Field(default=1000, ge=1, le=10000)
    llm_timeout_seconds: float = Field(default=45, ge=1, le=600)
    evaluation_timeout_seconds: float = Field(default=10, ge=1, le=120)


class EpisodicMemoryConfig(BaseModel):
    enabled: bool = False
    max_members: int = Field(default=30, ge=1, le=200)
    max_input_chars: int = Field(default=12000, ge=1000, le=50000)
    recall_scan_limit: int = Field(default=30, ge=1, le=100)
    max_injection_chars: int = Field(default=2000, ge=200, le=10000)


class ForgettingAgentConfig(BaseModel):
    """遗忘代理配置"""

    auto_cleanup_enabled: bool = Field(
        default=True, description="是否启用每日自动清理旧记忆"
    )
    auto_archived_enabled: bool = Field(
        default=False, description="自动清理候选是否归档而非删除"
    )
    cleanup_days_threshold: int = Field(
        default=30, ge=1, le=3650, description="清理天数阈值"
    )
    cleanup_importance_threshold: float = Field(
        default=0.3, ge=0.0, le=1.0, description="清理重要性阈值"
    )


class FilteringConfig(BaseModel):
    """过滤配置"""

    use_persona_filtering: bool = Field(default=True, description="是否使用人格过滤")
    use_session_filtering: bool = Field(default=True, description="是否使用会话过滤")
    memory_scope_mode: str = Field(
        default="legacy", pattern="^(legacy|session|user|global)$"
    )
    isolated_sessions: str = Field(default="", description="强制隔离的会话列表")


class AccessControlConfig(BaseModel):
    """记忆访问控制与身份映射配置。"""

    whitelist_enabled: bool = Field(default=False, description="是否启用记忆白名单")
    allowed_ids: str = Field(default="", description="允许使用长期记忆的标识列表")
    identity_aliases: str = Field(default="", description="跨平台用户身份别名")


class ProviderConfig(BaseModel):
    """Provider配置"""

    embedding_provider_id: str | None = Field(
        default=None, description="Embedding Provider ID"
    )
    llm_provider_id: str | None = Field(default=None, description="LLM Provider ID")
    llm_fallback_provider_ids: list[str] = Field(default_factory=list, max_length=3)
    llm_call_timeout_seconds: int = Field(default=0, ge=0, le=600)

    @model_validator(mode="after")
    def check_fallback_ids(self):
        ids = self.llm_fallback_provider_ids
        if any(not item or item != item.strip() for item in ids) or len(set(ids)) != len(ids):
            raise ValueError("备用模型 ID 不可为空、重复或带首尾空格")
        return self

    llm_stream_mode: str = Field(
        default="auto", pattern="^(auto|always|never)$",
        description="记忆处理 LLM 调用方式：auto 自动回退、always 流式、never 非流式",
    )


class ImportanceDecayConfig(BaseModel):
    """重要性衰减配置"""

    decay_rate: float = Field(default=0.01, ge=0.0, le=1.0, description="每日衰减率")
    access_decay_window_days: float = Field(
        default=30.0, ge=1.0, le=3650.0, description="访问频次强化的有效窗口天数"
    )
    access_decay_max_count: int = Field(
        default=10, ge=1, le=10000, description="抵消衰减所需的访问次数上限"
    )
    access_count_decay_multiplier: float = Field(
        default=0.5, ge=0.0, le=1.0, description="每日衰减后访问次数保留比例"
    )
    protected_importance_threshold: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description="达到该重要性的记忆不参与每日衰减",
    )


class MigrationSettings(BaseModel):
    """数据库迁移设置"""

    auto_migrate: bool = Field(default=True, description="是否启用自动迁移")
    create_backup: bool = Field(default=True, description="迁移前是否创建备份")
    auto_import_legacy: bool = Field(
        default=True, description="首次启动时自动导入旧插件 LivingMemory 的数据"
    )
    legacy_plugin_name: str = Field(
        default="astrbot_plugin_livingmemory",
        description="旧插件数据目录名（留空则自动探测）",
    )


class BackupSettings(BaseModel):
    """定期备份设置"""

    enabled: bool = Field(default=True, description="是否启用每日自动备份")
    keep_days: int = Field(
        default=7, ge=1, le=365, description="备份保留天数（超期自动删除）"
    )
    max_keep: int = Field(default=2, ge=1, le=50, description="最多保留的备份份数")
    max_total_size_mb: int = Field(
        default=1024, ge=64, le=102400, description="备份目录总体积上限(MB)"
    )
    skip_if_larger_than_mb: int = Field(
        default=512,
        ge=0,
        le=102400,
        description="数据库超过该体积(MB)时跳过备份，0=从不跳过",
    )


class IndexRebuildSettings(BaseModel):
    """索引重建设置"""

    batch_size: int = Field(default=50, ge=1, le=500, description="重建读取批量")
    embedding_batch_size: int = Field(
        default=8, ge=1, le=256, description="Embedding 请求批量"
    )
    tasks_limit: int = Field(default=1, ge=1, le=8, description="Embedding 并发上限")
    max_retries: int = Field(default=5, ge=1, le=8, description="批次最大重试次数")
    retry_base_delay: float = Field(
        default=30.0, ge=0.0, le=60.0, description="重试基础等待秒数"
    )
    batch_delay: float = Field(
        default=5.0, ge=0.0, le=10.0, description="读取批次间隔秒数"
    )
    request_delay: float = Field(
        default=5.0, ge=0.0, le=60.0, description="Embedding 请求间隔秒数"
    )
    max_failure_ratio: float = Field(
        default=0.02, ge=0.0, le=1.0, description="允许切换的最大失败比例"
    )


class GraphMemoryConfig(BaseModel):
    """Graph-memory retrieval configuration."""
    graph_evidence_enabled: bool = False
    graph_evidence_min_support: float = Field(default=0.5, ge=0, le=1)

    enabled: bool = Field(default=True, description="是否启用图记忆双路检索")
    document_route_weight: float = Field(
        default=0.65, ge=0.0, le=1.0, description="文档路权重"
    )
    graph_route_weight: float = Field(
        default=0.35, ge=0.0, le=1.0, description="图路权重"
    )
    cross_route_bonus: float = Field(
        default=0.08, ge=0.0, le=0.5, description="双路同时命中的额外加分"
    )
    expansion_limit: int = Field(
        default=24, ge=1, le=200, description="图邻居扩展候选上限"
    )
    expansion_hops: int = Field(
        default=1, ge=1, le=2, description="图关键词检索邻居扩展跳数"
    )
    second_hop_weight: float = Field(
        default=0.4, ge=0.0, le=1.0, description="二跳图扩展候选权重"
    )
    dynamic_route_weighting: bool = Field(
        default=True, description="是否按查询意图动态调整文档路和图路权重"
    )
    max_topics_per_memory: int = Field(
        default=6, ge=1, le=20, description="单条记忆最多索引主题数"
    )
    max_participants_per_memory: int = Field(
        default=8, ge=1, le=30, description="单条记忆最多索引参与者数"
    )
    max_facts_per_memory: int = Field(
        default=8, ge=1, le=30, description="单条记忆最多索引事实数"
    )
    # Atom-level memory configuration
    atom_enabled: bool = Field(
        default=True, description="是否启用记忆原子化（细化粒度+时间衰减）"
    )
    atom_maintenance_interval_hours: float = Field(
        default=24.0, ge=1.0, le=168.0, description="原子生命周期维护间隔(小时)"
    )
    atom_forget_delay_days: float = Field(
        default=7.0, ge=1.0, le=90.0, description="过期原子延迟遗忘天数"
    )
    atom_purge_delay_days: float = Field(
        default=30.0, ge=1.0, le=365.0, description="遗忘原子物理清理延迟天数"
    )
    max_edge_entries_per_memory: int = Field(
        default=0, ge=0, le=1000, description="单条记忆最多索引的关系数，0=不限制"
    )

    @model_validator(mode="after")
    def validate_route_weights(self):
        """Normalize route weights to sum to 1.0 for numerically stable fusion."""
        total = self.document_route_weight + self.graph_route_weight
        if total <= 0:
            self.document_route_weight = 0.65
            self.graph_route_weight = 0.35
        elif total != 1.0:
            self.document_route_weight = self.document_route_weight / total
            self.graph_route_weight = self.graph_route_weight / total
        return self


class MemoryConsolidationConfig(BaseModel):
    """记忆库定期整合配置"""

    enabled: bool = Field(
        default=False, description="是否启用记忆库定期整合（聚合/总结）"
    )
    trigger: str = Field(
        default="daily",
        pattern="^(daily|reflection)$",
        description="触发方式：daily=每日定时，reflection=每次反思时顺带执行",
    )
    granularity: str = Field(
        default="session",
        pattern="^(session|semantic)$",
        description="聚合粒度：session=同一会话，semantic=跨会话语义聚类",
    )
    keep_original: str = Field(
        default="archive",
        pattern="^(archive|delete)$",
        description="整合后旧记忆的处理方式：archive=归档保留，delete=直接删除",
    )
    min_memories_per_group: int = Field(
        default=3, ge=2, le=50, description="每组至少多少条记忆才触发整合"
    )
    min_age_days: int = Field(
        default=7, ge=0, le=3650, description="只整合创建时间早于 N 天的记忆"
    )
    max_importance: float = Field(
        default=0.5, ge=0.0, le=1.0, description="只整合重要度低于此值的记忆"
    )
    max_groups_per_run: int = Field(
        default=5, ge=1, le=100, description="每次运行最多整合的组数"
    )
    semantic_similarity_threshold: float = Field(
        default=0.7, ge=0.0, le=1.0, description="语义聚类模式下合并的最小相似度"
    )
    max_candidates: int = Field(
        default=500, ge=1, le=100000, description="单次整合读取的候选记忆条数上限"
    )
    max_group_size: int = Field(
        default=10, ge=2, le=100, description="单组最多包含的记忆条数"
    )
    min_run_interval_hours: float = Field(
        default=6.0, ge=0.0, le=168.0, description="两次整合的最小间隔小时数，0=不限制"
    )
    merge_input_char_budget: int = Field(
        default=12000,
        ge=1000,
        le=200000,
        description="送入 LLM 的合并提示词字符预算",
    )


class StorageMaintenanceConfig(BaseModel):
    """存储维护设置（日志清理 / 孤儿清理 / 数据库压实）"""

    auto_prune_write_ops: bool = Field(
        default=True, description="每日维护时自动清理已完成/失败的写操作日志"
    )
    write_ops_keep_days: float = Field(
        default=7.0, ge=0.0, le=365.0, description="已完成写操作日志保留天数"
    )
    write_ops_keep_max: int = Field(
        default=2000, ge=0, le=1000000, description="已完成写操作日志保留条数上限"
    )
    write_ops_failed_keep_days: float = Field(
        default=30.0, ge=0.0, le=365.0, description="失败写操作日志保留天数"
    )
    daily_vacuum: bool = Field(
        default=False, description="每日维护结束后执行 VACUUM 压实数据库"
    )
    graph_prune_orphans: bool = Field(
        default=False, description="每日维护时清理图谱孤儿数据"
    )
    sqlite_busy_timeout_seconds: float = Field(
        default=30.0,
        ge=1.0,
        le=300.0,
        description="SQLite 等待写锁的最长时间（秒）",
    )
    sqlite_lock_retries: int = Field(
        default=4,
        ge=0,
        le=10,
        description="SQLite 锁冲突时访问时间更新的重试次数",
    )
    sqlite_lock_retry_delay_seconds: float = Field(
        default=0.1,
        ge=0.01,
        le=2.0,
        description="SQLite 锁冲突重试的初始退避时间（秒）",
    )

class IdentitySettingsConfig(BaseModel):
    """身份标识设置（人名锚定 / 别名索引 / 昵称稳定性守卫）"""

    anchor_enabled: bool = Field(
        default=True, description="在事实文本里把人名改写为「昵称#账号尾号」"
    )
    anchor_format: str = Field(
        default="{name}#{tail}", description="锚定写法模板，必须包含 {name} 与 {tail}"
    )
    anchor_tail_length: int = Field(
        default=4, ge=0, le=32, description="取账号 ID 末尾多少位作为锚点（0=用完整 ID）"
    )
    alias_max_per_identity: int = Field(
        default=40, ge=1, le=500, description="每个账号最多保留多少个历史昵称"
    )
    alias_cache_max: int = Field(
        default=2000, ge=0, le=200000, description="别名内存快照的条数上限"
    )
    alias_cache_ttl_seconds: float = Field(
        default=300.0, ge=0.0, le=86400.0, description="别名内存快照的刷新间隔（秒）"
    )
    alias_query_expansion: bool = Field(
        default=True, description="检索时用旧昵称扩展查询词"
    )
    alias_backfill_on_start: bool = Field(
        default=True, description="首次启动时从既有记忆回填别名索引"
    )
    identity_guard_enabled: bool = Field(
        default=True, description="启用身份守卫：过滤机器人自称与异常改名"
    )
    identity_guard_max_tracked: int = Field(
        default=512, ge=16, le=100000, description="守卫最多同时跟踪多少个账号"
    )
    max_distinct_names_per_identity: int = Field(
        default=12,
        ge=2,
        le=200,
        description="同一账号在观察窗口内出现多少个不同昵称就判定为不稳定",
    )
    name_stability_window_hours: float = Field(
        default=24.0, ge=0.1, le=8760.0, description="昵称稳定性观察窗口（小时）"
    )


SESSION_OVERRIDE_PATHS = {
    "recall_engine.image_caption_recall_enabled",
    "recall_engine.followup_enabled",
    "recall_engine.followup_ttl_seconds",
    "recall_engine.followup_max_turns",
    "recall_engine.followup_max_memories",
    "reflection_engine.idle_summary.enabled",
    "reflection_engine.idle_summary.idle_minutes",
    "reflection_engine.idle_summary.min_messages",
    "reflection_engine.idle_summary.cooldown_minutes",
}


class SessionPolicyConfig(BaseModel):
    """Explicit full-origin rules; no wildcard identity or scope changes."""

    overrides: list[dict[str, Any]] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def check_overrides(self):
        seen = set()
        for rule in self.overrides:
            if set(rule) != {"session_id", "settings"}:
                raise ValueError("会话规则必须包含 session_id 和 settings")
            origin = rule["session_id"]
            if not isinstance(origin, str) or not origin.strip() or len(origin) > 512 or origin != origin.strip() or len(origin.split(":")) < 3 or any(c in origin for c in "*?\n\r"):
                raise ValueError("会话规则需使用完整 unified_msg_origin，不支持通配符")
            if origin in seen:
                raise ValueError("会话规则不能重复")
            seen.add(origin)
            settings = rule["settings"]
            if not isinstance(settings, dict) or set(settings) - SESSION_OVERRIDE_PATHS:
                raise ValueError("会话规则包含不支持的设置")
            for path, value in settings.items():
                section, *parts = path.split(".")
                model = RecallEngineConfig if section == "recall_engine" else ReflectionEngineConfig
                candidate = model().model_dump()
                target = candidate
                for part in parts[:-1]:
                    target = target[part]
                target[parts[-1]] = value
                parsed = model.model_validate(candidate, strict=True).model_dump()
                target = parsed
                for part in parts:
                    target = target[part]
                if type(value) is not type(target):
                    raise ValueError("会话设置值类型不正确")
        return self


class PluginServiceConfig(BaseModel):
    enabled: bool = False


class AnamnesisConfig(BaseModel):
    """完整插件配置"""

    session_manager: SessionManagerConfig = Field(default_factory=SessionManagerConfig)
    session_policy: SessionPolicyConfig = Field(default_factory=SessionPolicyConfig)
    plugin_service: PluginServiceConfig = Field(default_factory=PluginServiceConfig)
    recall_engine: RecallEngineConfig = Field(default_factory=RecallEngineConfig)
    reflection_engine: ReflectionEngineConfig = Field(
        default_factory=ReflectionEngineConfig
    )
    agent_tools: AgentToolsConfig = Field(default_factory=AgentToolsConfig)
    user_profile: UserProfileConfig = Field(default_factory=UserProfileConfig)
    memory_administration: MemoryAdministrationConfig = Field(default_factory=MemoryAdministrationConfig)
    episodic_memory: EpisodicMemoryConfig = Field(default_factory=EpisodicMemoryConfig)
    forgetting_agent: ForgettingAgentConfig = Field(
        default_factory=ForgettingAgentConfig
    )
    access_control: AccessControlConfig = Field(default_factory=AccessControlConfig)
    filtering_settings: FilteringConfig = Field(default_factory=FilteringConfig)
    provider_settings: ProviderConfig = Field(default_factory=ProviderConfig)
    migration_settings: MigrationSettings = Field(default_factory=MigrationSettings)
    index_rebuild_settings: IndexRebuildSettings = Field(
        default_factory=IndexRebuildSettings
    )
    backup_settings: BackupSettings = Field(default_factory=BackupSettings)
    storage_maintenance: StorageMaintenanceConfig = Field(
        default_factory=StorageMaintenanceConfig
    )
    graph_memory: GraphMemoryConfig = Field(default_factory=GraphMemoryConfig)
    fusion_strategy: FusionStrategyConfig = Field(
        default_factory=FusionStrategyConfig, description="结果融合策略配置"
    )
    importance_decay: ImportanceDecayConfig = Field(
        default_factory=ImportanceDecayConfig, description="重要性衰减配置"
    )
    memory_consolidation: MemoryConsolidationConfig = Field(
        default_factory=MemoryConsolidationConfig, description="记忆库定期整合配置"
    )
    identity_settings: IdentitySettingsConfig = Field(
        default_factory=IdentitySettingsConfig, description="身份标识与人名锚定配置"
    )

    model_config = {"extra": "allow"}  # 允许额外字段，向前兼容


def validate_config(raw_config: dict[str, Any]) -> AnamnesisConfig:
    """
    验证并返回规范化的配置对象。

    Args:
        raw_config: 原始配置字典

    Returns:
        AnamnesisConfig: 验证后的配置对象

    Raises:
        ValueError: 配置验证失败
    """
    try:
        config = AnamnesisConfig(**raw_config)
        logger.info("配置验证成功")
        return config
    except Exception as e:
        logger.error(f"配置验证失败: {e}")
        raise ValueError(f"插件配置无效: {e}") from e


def get_default_config() -> dict[str, Any]:
    """
    获取默认配置字典。

    Returns:
        dict[str, Any]: 默认配置
    """
    return AnamnesisConfig().model_dump()


def merge_config_with_defaults(user_config: dict[str, Any]) -> dict[str, Any]:
    """
    将用户配置与默认配置合并。

    Args:
        user_config: 用户提供的配置

    Returns:
        dict[str, Any]: 合并后的配置
    """
    default_config = get_default_config()

    def deep_merge(default: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
        """深度合并两个字典"""
        result = default.copy()
        for key, value in user.items():
            if (
                key in result
                and isinstance(result[key], dict)
                and isinstance(value, dict)
            ):
                result[key] = deep_merge(result[key], value)
            else:
                result[key] = value
        return result

    merged = deep_merge(default_config, user_config)
    logger.debug("配置已与默认值合并")
    return merged


# ---------------------------------------------------------------------------
# 逐项配置修正
#
# AstrBot 保存插件配置时只校验“类型”（见其 dashboard services 的
# validate_config），不会校验 ge/le/pattern 这类范围约束；本模块则对配置施行
# 整体校验，任一单项越界都会让配置整包回退为默认值，导致用户其他设置无感
# 丢失。因此这里提供逐项修正：以 Pydantic 模型生成的 JSON Schema 为唯一
# 事实源，把每项值修正到允许范围后再整体验证。
# ---------------------------------------------------------------------------

_TRUE_STRINGS = {"1", "true", "yes", "on", "y"}
_FALSE_STRINGS = {"0", "false", "no", "off", "n"}


def _build_section_schema() -> dict[str, dict[str, dict[str, Any]]]:
    """从 AnamnesisConfig 的 JSON Schema 提取各节字段约束（唯一事实源）。"""
    schema = AnamnesisConfig.model_json_schema()
    defs = schema.get("$defs", {})
    sections: dict[str, dict[str, dict[str, Any]]] = {}
    for section_name, section_meta in schema.get("properties", {}).items():
        if not isinstance(section_meta, dict):
            continue
        ref = section_meta.get("$ref")
        class_name = ref.rsplit("/", 1)[-1] if isinstance(ref, str) else ""
        class_schema = defs.get(class_name)
        if not isinstance(class_schema, dict):
            continue
        fields: dict[str, dict[str, Any]] = {}
        for field_name, field_meta in class_schema.get("properties", {}).items():
            if isinstance(field_meta, dict):
                fields[field_name] = field_meta
        sections[section_name] = fields
    return sections


def _force_number(
    value: Any, field_meta: dict[str, Any]
) -> tuple[int | float | None, bool]:
    """把任意值强转为字段要求的数值类型。

    Returns:
        (数值或 None, 是否发生修正)
    """
    is_integer = field_meta.get("type") == "integer"
    if isinstance(value, bool):
        return None, True
    if isinstance(value, int):
        return value, False
    if isinstance(value, float):
        if not math.isfinite(value):
            return None, True
        if is_integer:
            if value.is_integer():
                return int(value), True
            return None, True
        return value, False
    if isinstance(value, str):
        text = value.strip()
        try:
            number: int | float = int(text) if is_integer else float(text)
            if isinstance(number, float) and not math.isfinite(number):
                return None, True
            return number, True
        except (ValueError, OverflowError):
            pass
        try:
            number = float(text)
        except (ValueError, OverflowError):
            return None, True
        if not math.isfinite(number):
            return None, True
        if is_integer:
            if number.is_integer():
                return int(number), True
            return None, True
        return number, True
    return None, True


def _force_bool(value: Any) -> tuple[bool | None, bool]:
    """把任意值强转为布尔。

    Returns:
        (布尔值或 None, 是否发生修正)
    """
    if isinstance(value, bool):
        return value, False
    if isinstance(value, int) and value in (0, 1):
        return bool(value), True
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _TRUE_STRINGS:
            return True, True
        if text in _FALSE_STRINGS:
            return False, True
    return None, True


def normalize_config(
    raw_config: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """逐项把配置修正到字段允许范围，保证坏值不再拖垮整包配置。

    - 数值越界：截断到最近边界；无法解析：回退该字段默认值。
    - 字符串 pattern 不符或类型错误：回退该字段默认值。
    - 布尔类型错误：按常见写法转换，无法转换则回退默认值。
    - 结构损坏（节不是 dict）：仅该节重置为默认值。

    Returns:
        (修正后的配置字典, 修正记录列表)。每条记录形如
        ``{"path": "recall_engine.top_k", "old": 60, "new": 50}``
    """
    section_schema = _build_section_schema()
    model_schema = AnamnesisConfig.model_json_schema()
    definitions = model_schema.get("$defs", {})
    corrections: list[dict[str, Any]] = []
    config = dict(raw_config)

    def resolve_schema(field_meta: dict[str, Any]) -> dict[str, Any]:
        ref = field_meta.get("$ref")
        if isinstance(ref, str):
            return definitions.get(ref.rsplit("/", 1)[-1], {})
        for key in ("anyOf", "allOf"):
            choices = field_meta.get(key)
            if isinstance(choices, list):
                for choice in choices:
                    if isinstance(choice, dict) and choice.get("type") == "object":
                        return resolve_schema(choice)
        return field_meta

    def record(path: str, old: Any, new: Any, reason: str) -> None:
        corrections.append({"path": path, "old": old, "new": new, "reason": reason})

    def normalize_fields(value: dict[str, Any], fields: dict[str, Any], defaults: dict[str, Any], prefix: str) -> None:
        for field_name, raw_value in list(value.items()):
            field_meta = fields.get(field_name)
            if not isinstance(field_meta, dict):
                continue
            path = f"{prefix}.{field_name}" if prefix else field_name
            resolved = resolve_schema(field_meta)
            nested_fields = resolved.get("properties")
            if isinstance(nested_fields, dict):
                if not isinstance(raw_value, dict):
                    replacement = deepcopy(defaults.get(field_name, {}))
                    value[field_name] = replacement
                    record(path, raw_value, replacement, "结构无效，已重置为默认配置")
                    continue
                replacement = dict(raw_value)
                value[field_name] = replacement
                normalize_fields(replacement, nested_fields, defaults.get(field_name, {}), path)
                continue

            if path == "provider_settings.llm_fallback_provider_ids":
                try:
                    ProviderConfig(llm_fallback_provider_ids=raw_value)
                except ValidationError:
                    value[field_name] = []
                    record(path, raw_value, [], "备用模型列表无效，已禁用备用调用")
                continue

            # New session overrides are a list of security-sensitive, exact-origin
            # rules. Drop a malformed entry without losing unrelated plugin config.
            if path == "session_policy.overrides":
                if not isinstance(raw_value, list):
                    value[field_name] = []
                    record(path, raw_value, [], "结构无效，已重置为空列表")
                    continue
                valid = []
                seen_origins = set()
                for item in raw_value[:200]:
                    try:
                        parsed = SessionPolicyConfig(overrides=[item]).model_dump()["overrides"][0]
                        if parsed["session_id"] in seen_origins:
                            raise ValueError("duplicate session origin")
                    except (ValidationError, ValueError, TypeError):
                        continue
                    else:
                        valid.append(parsed)
                        seen_origins.add(parsed["session_id"])
                if len(valid) != len(raw_value):
                    value[field_name] = valid
                    record(path, raw_value, valid, "会话规则无效、重复或超限，已忽略对应项")
                continue

            field_type = resolved.get("type")
            new_value = raw_value
            changed = False
            if field_type in ("integer", "number"):
                new_value, changed = _force_number(raw_value, resolved)
                if new_value is None:
                    new_value = resolved.get("default", defaults.get(field_name))
                    changed = True
                if new_value is not None:
                    minimum, maximum = resolved.get("minimum"), resolved.get("maximum")
                    if minimum is not None and new_value < minimum:
                        new_value, changed = minimum, True
                    if maximum is not None and new_value > maximum:
                        new_value, changed = maximum, True
            elif field_type == "boolean":
                new_value, changed = _force_bool(raw_value)
                if new_value is None:
                    new_value = resolved.get("default", defaults.get(field_name))
                    changed = True
            elif field_type == "string":
                if not isinstance(raw_value, str):
                    new_value = resolved.get("default", defaults.get(field_name, ""))
                    changed = True
                else:
                    pattern = resolved.get("pattern")
                    if pattern is not None and not re.fullmatch(pattern, raw_value):
                        new_value = resolved.get("default", defaults.get(field_name, ""))
                        changed = True
                    maximum = resolved.get("maxLength")
                    if not changed and maximum is not None and len(raw_value) > maximum:
                        new_value, changed = raw_value[:maximum], True
            elif field_type == "array" and not isinstance(raw_value, list):
                new_value = deepcopy(resolved.get("default", defaults.get(field_name, [])))
                changed = True

            if changed:
                value[field_name] = new_value
                record(path, raw_value, new_value, "超出允许范围或类型无效，已自动修正")

    defaults_all = get_default_config()
    for section_name, section_meta in list(config.items()):
        fields_meta = section_schema.get(section_name)
        if fields_meta is None:
            continue  # 非模型节（如 bot_language）不在修正范围内
        if not isinstance(section_meta, dict):
            default_section = deepcopy(defaults_all.get(section_name, {}))
            config[section_name] = default_section
            record(section_name, section_meta, default_section, "结构无效，已重置为默认配置")
            continue
        section_copy = dict(section_meta)
        config[section_name] = section_copy
        normalize_fields(section_copy, fields_meta, defaults_all.get(section_name, {}), section_name)

    return config, corrections


def validate_runtime_config_changes(
    current_config: AnamnesisConfig, changes: dict[str, Any]
) -> bool:
    """
    验证运行时配置更改是否有效。

    Args:
        current_config: 当前配置
        changes: 要更改的配置项

    Returns:
        bool: 是否有效
    """
    try:
        # 创建更新后的配置副本进行验证
        updated_dict = current_config.model_dump()

        def update_nested_dict(target: dict[str, Any], updates: dict[str, Any]):
            for key, value in updates.items():
                if "." in key:
                    # 处理嵌套键，如 "recall_engine.top_k"
                    parts = key.split(".")
                    current = target
                    for part in parts[:-1]:
                        if part not in current:
                            current[part] = {}
                        current = current[part]
                    current[parts[-1]] = value
                else:
                    target[key] = value

        update_nested_dict(updated_dict, changes)

        # 验证更新后的配置
        AnamnesisConfig(**updated_dict)
        return True

    except Exception as e:
        logger.error(f"运行时配置更改验证失败: {e}")
        return False
