# 配置参考

3.9.0 将完整配置 schema 放入 Dashboard「设置」：共 205 个配置字段，其中 20 项是常用设置，其余可在高级配置中分类浏览和搜索；支持只看非默认值、还原默认值及输入校验。修改保存在 AstrBot 插件配置中，重载插件后统一生效。新增的备用 LLM Provider 链与单次调用超时默认关闭；选择备用 Provider 会在主模型失败后将同一提示词和对话内容发送给它，请确认这些 Provider 的数据策略适合你的场景。图谱皮肤、背景和布局偏好仅保存在浏览器，不属于服务端插件配置。

3.9.0 同时增加了诊断页；用量只统计本次插件加载以来记忆处理器成功的 LLM 调用。Token 缺失时按输入/输出字符估算，不保留提示词或模型回复。完整取舍见[3.9.0 上游适配说明](upstream-sync-3.9.0.md)。

3.8.0 增加短追问、空闲总结、实际召回追踪、Embedding 前缀、精确会话覆盖和可选只读服务。各项默认值与边界见下文；LivingMemory 2.18.0 适配范围见[上游适配说明](upstream-sync-3.8.0.md)。

3.5.0 新增画像审核、时间查询与管理工作流配置，默认值和用法见 [3.5.0 更新](/memorix-adaptations-3.5.0)。

3.4.0 新增融合算法、分窗、分步工具和近重复合并开关，详见 [适配说明](/upstream-sync-3.4.0)。dashboard 设置页支持分类搜索与校验保存，重载插件后统一生效。

Anamnesis 的默认配置已经适合大多数场景。真正需要调整的通常是模型 Provider、召回规模、记忆隔离、图谱检索和备份清理。

> [!NOTE]
> 每个数值配置项都有硬性允许范围，在 AstrBot 配置页以滑条+数字输入框展示，悬停提示与 [配置参考] 表格均可查看。超出范围的值在插件加载时会被自动修正到最近边界（非法值回退该项默认值），并逐项输出 warning 日志和写回配置文件——单项坏值不会再导致整包配置回退为默认值。

## 推荐配置模板

| 场景 | 建议 |
| --- | --- |
| 新手默认使用 | 只配置 `provider_settings.llm_provider_id` 和 `provider_settings.embedding_provider_id`，其他保持默认 |
| 私聊长期助手 | 开启人格隔离和会话隔离，`summary_trigger_rounds` 保持 8-12 |
| 群聊陪伴 | 开启 `session_manager.enable_full_group_capture`，适当增大 `context_window_size` |
| 低配服务器 | 减小 `index_rebuild_settings.embedding_batch_size`，保持 `tasks_limit = 1`，增大请求间隔 |
| 高质量召回 | 开启图记忆和原子化，`recall_engine.top_k` 设置为 5-8 |
| 成本敏感 | 降低 `top_k`，关闭跨轮次扩展检索，适当增大总结触发轮次 |

## 模型 Provider

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `provider_settings.embedding_provider_id` | 空 | 用于向量化记忆。留空使用首个可用的 Embedding Provider，建议显式选择 |
| `provider_settings.llm_provider_id` | 空 | 用于总结对话和评估记忆重要性。留空使用 AstrBot 默认 LLM |
| `provider_settings.llm_stream_mode` | `auto` | 记忆处理的 LLM 调用方式：`auto` 遇到明确不支持非流式的错误才转流式，`always` 始终流式，`never` 始终非流式 |
| `provider_settings.llm_fallback_provider_ids` | `[]` | 主 LLM 调用失败后依次尝试的备用 Provider ID，最多 3 个；默认关闭。启用后同一提示词和对话内容会发送给这些 Provider |
| `provider_settings.llm_call_timeout_seconds` | `0` | 单次模型调用超时，`0` 表示不增加插件级限制；可设为 `1–600` 秒，每个 Provider 分别计时 |

建议明确设置 Embedding Provider 并保持模型稳定，不要频繁更换；留空时首个可用模型可能随宿主配置变动。更换 Embedding 后，如发现旧记忆召回异常，可执行 `/anam rebuild-index`。

流式模式仅接受 Provider 在流结束时返回的完整响应。缺少完整响应或流中断会按重试/备用模型策略处理，不会把半截正文写成记忆；网络错误、鉴权错误不会触发自动转流式。`llm_call_timeout_seconds` 为 `0` 时不额外增加插件级超时，Provider 或调用方已有的限制仍然有效。

## 会话管理

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `session_manager.enable_full_group_capture` | `true` | 捕获群聊中未直接 @Bot 的消息，用于建立完整群聊背景 |
| `session_manager.context_window_size` | `50` | 传给总结与上下文分析的历史消息窗口 |
| `session_manager.max_messages_per_session` | `1000` | 单会话数据库保留消息上限 |
| `session_manager.cleanup_batch_size` | `50` | 超限后每批清理的已总结旧消息数量 |

群聊消息量很大时，可以适当降低 `context_window_size` 或关闭全量群聊捕获。

## 召回与注入

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `recall_engine.top_k` | `5` | 每轮自动召回的记忆数量 |
| `recall_engine.max_query_chars` | `2000` | 检索查询字符上限，可按嵌入模型能力调到 `8000` 等值（范围 `256–32000`，修改后重载插件）。自动召回超长时保留当前消息首尾、优先削减旧上下文；原消息及时间解析使用的原文保持完整。文档/图谱向量、时间检索、LLM 工具和 WebUI 召回测试共用此上限。 |
| `recall_engine.search_timeout_seconds` | `5.0` | 每轮自动检索最多等待的秒数；超时则跳过本轮记忆注入但不影响回复，设为 `0` 表示不限时（范围 `0–600`） |
| `recall_engine.injection_max_chars` | `6000` | 单轮自动记忆注入的总字符预算，含说明和边界；伪工具模式限制结果 JSON，`0` 不限（范围 `0–100000`） |
| `recall_engine.injection_entry_max_chars` | `1200` | 单条自动召回记忆的展示长度上限，`0` 不限（范围 `0–20000`） |
| `recall_engine.max_k` | `10` | Agent 主动检索工具允许返回的最大数量 |
| `recall_engine.importance_weight` | `1.0` | 重要性在最终排序中的权重 |
| `recall_engine.min_importance_for_retrieval` | `0.0` | 最低重要性阈值，`0` 表示不过滤 |
| `recall_engine.min_similarity_for_retrieval` | `0.0` | 最低向量相似度；纯关键词命中不受影响 |
| `recall_engine.recent_memory_count` | `2` | 每次召回为近期记忆保留的槽位数 |
| `recall_engine.recent_memory_max_age_hours` | `72` | 近期记忆保底的时间窗口 |
| `recall_engine.memory_type_filter` | `all` | 设为 `event_only` 可排除明确的纯偏好/关系记忆 |
| `recall_engine.fallback_to_vector` | `true` | 混合检索失败时降级到向量检索 |
| `recall_engine.rerank_enabled` | `false` | 启用 Rerank 模型对融合候选按查询相关性重排序 |
| `recall_engine.rerank_provider_id` | `""` | AstrBot 中 Rerank 类型提供商的 ID，留空则跳过 |
| `recall_engine.rerank_candidates` | `20` | 送入 Rerank 的融合候选数量（2–100），重排序后保留 top_k |
| `recall_engine.injection_method` | `extra_user_content` | 记忆注入到 LLM 请求的位置或形式 |
| `recall_engine.inject_with_recent_context` | `false` | 是否拼接最近对话扩展查询 |
| `recall_engine.search_cache_enabled` | `true` | 是否启用短期检索缓存 |

自动召回默认最多等待 5 秒，主要用于避免慢速 Embedding、SQLite 或 FAISS 检索阻塞 LLM 回复。可以在 AstrBot 的 Anamnesis 配置页直接调整 `search_timeout_seconds`；低配或远程 Provider 可提高到 10–30 秒，若希望完全沿用旧的不限时行为则填 `0`。超时只跳过当前轮的记忆注入，不会取消或影响后续对话。

`extra_user_content` 是最稳妥的默认注入方式。Gemini Provider 下选择 `fake_tool_call` 会自动降级到 `extra_user_content`；DeepSeek V4 thinking 模式现在可以直接使用普通 `fake_tool_call`，旧的 `fake_tool_call_deepseek_v4` 仅作为兼容别名保留，并会自动回退到 `fake_tool_call`。

### 图片描述、短追问与召回追踪

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `recall_engine.image_caption_recall_enabled` | `true` | 当前消息含真实图片时，复用 AstrBot 已放入请求的图片描述补充自动召回查询；不额外调用视觉模型。适配器未提供描述时不产生图片语义查询。 |
| `recall_engine.followup_enabled` | `false` | 为明确的短承接问题复核上一轮实际注入且仍然有效的少量记忆，不增加模型调用；只在会话、发送者、对话分支、来源作用域和人格均匹配时接续。 |
| `recall_engine.trace_enabled` | `true` | 有界记录实际召回诊断，供 Dashboard 运行管理页查看；只保留在内存，插件重载后清空。 |
| `recall_engine.trace_max_entries` | `100` | 内存追踪记录总数上限（10–500）。 |
| `recall_engine.trace_store_query` | `false` | 允许追踪记录在内存中保留限长查询正文；仅在排查需要时开启。默认只记录长度，不记录查询正文。 |
| `recall_engine.embedding_query_prefix` | 空 | 仅在 Embedding 模型要求时添加到查询向量输入，例如 `query: `；不改变文档向量。 |
| `recall_engine.embedding_doc_prefix` | 空 | 添加到新写入的文档向量输入，例如 `passage: `；修改后会触发文档与已启用图谱的向量代际重建。 |

Embedding 前缀只作用于 Anamnesis 发给 Provider 的文本，不会改写聊天内容或数据库原文。设置查询前缀后，已存文档向量仍可复用；更换或补充文档前缀会改变向量语义，需等待启动维护自动检测并重建。确认 `/anam status` 中的索引维护完成后再评估召回结果。

长度预算只裁剪本轮展示，数据库中的原文保持完整，用户档案仍使用独立的 `user_profile.max_injection_chars`。普通文本保留完整边界标记；预算小到容不下说明时跳过注入。伪工具模式保留可解析的 JSON 与准确的结果数量。

3.3.0 的 BM25 会为连续中文段补充相邻双字词，缓解“西湖”与“西湖区”等分词差异。新增、编辑和查询使用同一规则；旧索引若要立即获得此改善，可手动执行 `/anam rebuild-index`。重建会调用 Embedding Provider，请留意耗时和费用。此次上游适配的范围见[更新评估](/upstream-review-2026-10-25)。

## 记忆隔离

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `filtering_settings.use_persona_filtering` | `true` | 只召回当前人格相关记忆 |
| `filtering_settings.memory_scope_mode` | `legacy` | `legacy` 保持旧行为；也可按会话、用户或全局共享 |
| `filtering_settings.use_session_filtering` | `true` | 仅在 `legacy` 模式下控制会话过滤 |
| `filtering_settings.isolated_sessions` | 空 | 始终强制隔离的完整会话 ID，每行一个 |
| `access_control.whitelist_enabled` | `false` | 仅允许名单内身份使用长期记忆 |
| `access_control.allowed_ids` | 空 | 用户 ID、`平台:用户 ID`、群组 ID 或完整会话 ID |
| `access_control.identity_aliases` | 空 | `来源身份=统一名称`，每行一个 |

`user` 模式让同一平台用户在不同群聊和私聊共享记忆；`global` 模式让所有非例外会话共享。`isolated_sessions` 的优先级最高；在 `legacy` 模式关闭会话过滤并配置例外后，非例外会话也会进入专用全局作用域，避免读取例外会话。开启白名单但名单为空会拒绝所有自动捕获、总结、召回和 Agent 记忆工具。

身份别名按 `平台:用户 ID`、用户 ID、当前用户名的顺序匹配，并在对话总结前替换显示名称。作用域配置只影响升级后新写入的记忆，现有记忆不会自动迁移或重新生成向量。

## 人物身份与昵称

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `identity_settings.anchor_enabled` | `true` | 把关键事实里的人名改写成「昵称#账号尾号」 |
| `identity_settings.anchor_format` | `{name}#{tail}` | 锚定写法模板，必须同时含 `{name}` 和 `{tail}` |
| `identity_settings.anchor_tail_length` | `4` | 锚点取账号 ID 末尾位数，`0` 表示用完整 ID |
| `identity_settings.alias_max_per_identity` | `40` | 每个账号保留的历史昵称数量上限 |
| `identity_settings.alias_cache_max` | `2000` | 别名内存快照条数上限，`0` 表示不缓存 |
| `identity_settings.alias_cache_ttl_seconds` | `300` | 别名快照的懒刷新间隔（秒） |
| `identity_settings.alias_query_expansion` | `true` | 检索时用同账号的其它昵称扩展关键词 |
| `identity_settings.alias_backfill_on_start` | `true` | 别名表为空时从已有记忆元数据分批回填 |
| `identity_settings.identity_guard_enabled` | `true` | 过滤会污染记忆的身份数据并归一 Bot 自称 |
| `identity_settings.identity_guard_max_tracked` | `512` | 守卫在内存里跟踪的账号数上限 |
| `identity_settings.max_distinct_names_per_identity` | `12` | 窗口内昵称数超过该值即判定昵称不可靠 |
| `identity_settings.name_stability_window_hours` | `24` | 统计改名次数的时间窗口（小时） |

昵称既不唯一也不稳定，但事实节点按文本做主键。不锚定时，两个用了同一个昵称的不同账号会共用一个人物节点，A 做的事就会被算到 B 头上；同一个人改名之后，旧记忆也会退化成另一个陌生人。锚定把账号尾号焊进事实文本，别名库则记住每个账号用过的所有昵称，让改名前的记忆仍然搜得到。

锚定只影响写入长期记忆的事实文本，注入给模型的摘要和原始对话不受影响。修改 `anchor_format` 或 `anchor_tail_length` 不会重写已有记忆，新旧写法会共存一段时间，直到旧记忆自然衰减。

`alias_cache_max` 和 `identity_guard_max_tracked` 是这一组里唯一两项直接决定常驻内存的配置：前者是别名表的内存快照条数，后者是守卫为判断改名频率保留的账号数。1 GB 级别的小机器可以把它们分别降到 `500` 和 `128`；`alias_cache_max` 填 `0` 会彻底关闭快照，每次检索都回查 SQLite。

历史数据里已经写错的归属，用 `/anam identity` 体检、`/anam fix-identity` 修复，详见[命令速查](/commands)。

## 总结与生命周期

3.8.0 的 Dashboard「运行管理」页可按完整来源会话提交手动总结任务并查看窗口进度。`/anam summarize [message_count]` 命令仍可在当前会话执行，任务启动后也会报告 Dashboard 进度入口。指定条数会重总结最近 N 条消息。

空闲总结默认关闭。打开后，只对已记录完整机器人回复边界且达到空闲时间、消息数和冷却条件的会话运行；它使用现有 LLM 总结 Provider，不会回补没有安全边界的旧历史。

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `reflection_engine.idle_summary.enabled` | `false` | 启用空闲会话后台总结；会增加 LLM 调用。 |
| `reflection_engine.idle_summary.idle_minutes` | `30` | 完整机器人回复后至少空闲的分钟数。 |
| `reflection_engine.idle_summary.min_messages` | `4` | 启动空闲总结所需的最少未总结消息数。 |
| `reflection_engine.idle_summary.cooldown_minutes` | `60` | 同一会话两次空闲总结之间的最短间隔。 |

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `reflection_engine.summary_trigger_rounds` | `10` | 达到多少轮对话后触发总结 |
| `reflection_engine.include_source_time_tags` | `true` | 从原始消息时间写入来源日期标签 |
| `reflection_engine.source_retention_importance_threshold` | `0.8` | 达到阈值时独立保留原始消息 |
| `importance_decay.decay_rate` | `0.01` | 每日重要性衰减比例 |
| `importance_decay.access_decay_window_days` | `30.0` | 访问强化的时间窗口 |
| `importance_decay.access_decay_max_count` | `10` | 最大访问强化次数 |
| `importance_decay.protected_importance_threshold` | `1.0` | 达到阈值的记忆不参与每日衰减 |

如果你希望机器人更快记住短期上下文，可以降低 `summary_trigger_rounds`；如果希望减少 LLM 调用成本，可以提高它。

保留的原文只写入 SQLite `memory_sources` 表，不进入向量、BM25、图或原子索引，因此不会增加向量数量。它会增加数据库磁盘占用。Dashboard 详情的重新总结会调用一次 LLM，并替换原记忆、重新生成 Embedding 和全部派生索引。

## Agent 主动工具

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `agent_tools.enable_recall_tool` | `true` | 注册 `anamnesis_recall_memory`，允许 Agent 主动检索长期记忆 |
| `agent_tools.enable_memorize_tool` | `false` | 注册 `anamnesis_memorize_memory`，允许 Agent 主动写入长期记忆 |
| `agent_tools.enable_forget_tool` | `false` | 注册 `anamnesis_forget_memory`，仅按当前作用域中的准确记忆 ID 删除；建议先用主动回忆工具获取 ID |

主动写入工具更强，也更需要模型自律。建议先只开启主动回忆，确认效果稳定后再启用主动写入。

## 会话单独设置与跨插件读取

设置页的「常用设置」用于过滤常用项目，「高级配置」支持按类别浏览和搜索所有设置。可用 `session_policy.overrides` 为完整 `unified_msg_origin` 指定有限配置，不支持通配符，也不能改写记忆作用域或授权边界。允许的字段只有图片召回、追问参数和空闲总结参数：

`recall_engine.image_caption_recall_enabled`、`recall_engine.followup_enabled`、`recall_engine.followup_ttl_seconds`、`recall_engine.followup_max_turns`、`recall_engine.followup_max_memories`、`reflection_engine.idle_summary.enabled`、`reflection_engine.idle_summary.idle_minutes`、`reflection_engine.idle_summary.min_messages`、`reflection_engine.idle_summary.cooldown_minutes`。

示例：

```json
[
  {
    "session_id": "aiocqhttp:GroupMessage:123456",
    "settings": {
      "recall_engine.followup_enabled": true,
      "reflection_engine.idle_summary.enabled": false
    }
  }
]
```

`plugin_service.enabled` 默认 `false`，且只在 AstrBot 4.30.4 或更高版本注册宿主内的 `memory-recall` 只读服务。管理员须在 Dashboard 运行管理页为一个完整来源会话和明确人格签发有期限授权；令牌仅展示一次，可撤销。调用方只能按授权范围读取近期记忆或搜索记忆，没有写入、原文消息或个人档案接口；它不是 HTTP 服务。

## 用户个人档案（Beta）

用户档案独立保存在 `conversations.db`，不参与 Top-K 排序；开启后会在普通记忆总结成功后，额外调用 LLM 从**当前发送者本人**的原话提取明确事实，有候选时默认再进行一次独立语境核验。每轮使用临时内容注入，普通记忆检索关闭或超时时仍可使用。默认按平台、用户身份和 `unified_msg_origin` 聊天来源隔离：不同群聊/私聊不会共享档案。同一聊天中，`/new` 和 `/reset` 只清理短期对话，不会删除该聊天的档案或长期记忆；这里的“会话”不是每次 `/new` 生成的对话记录。

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `user_profile.enabled` | `false` | 开关；关闭时不提取、不注入，也不会额外调用 LLM |
| `user_profile.scope_mode` | `session` | `session` 按聊天来源隔离；`user` 同平台同身份跨聊天共享。`filtering_settings.isolated_sessions` 中的聊天始终隔离 |
| `user_profile.max_items` | `40` | 每个档案作用域自动维护的普通事实数；暂停采用的审核记录另行保留 |
| `user_profile.max_injection_chars` | `3000` | 单轮档案注入字符上限 |
| `user_profile.volatile_ttl_days` | `7` | 当前状态等临时事实的有效天数 |
| `user_profile.extraction_max_chars` | `12000` | 单次提取的完整连续消息窗口预算，其他发言仅作语境 |
| `user_profile.llm_max_retries` | `1` | 档案提取 LLM 的额外重试次数 |
| `user_profile.verify_real_world_facts` | `true` | 对候选独立核验本人自述、现实情况及原句含义；疑问或失败不写入 |
| `user_profile.verification_timeout` | `45` | 独立档案核验超时秒数，允许 1–180；与检索超时分别设置 |

3.5.18 默认在有候选时增加一次独立批量核验，不带角色人格。完整消息的玩笑、假设、引用和否定语境必须保留；二次元“老婆”不等于现实已婚，明确现实自述的婚姻仍可记录。超时、失败或结果不完整只跳过未核实候选。关闭独立核验可减少调用，但会增加语义误记风险；已有原话归属和明显语境过滤仍生效。这里核验的是新候选，旧档案不会自动清空，可通过详情的“暂停采用”停止注入并保留审计历史。

Dashboard 的“用户档案”页以联系人卡片展示档案摘要、最近群聊/用户和更新时间；可搜索用户昵称或 ID，并从常用群快捷项或群名/群号搜索快速限定群来源。群筛选下，卡片预览、计数和详情只包含该群来源的事实与证据。点击卡片打开完整事实区，可按类别和来源聊天浏览，编辑内容、类别、置信度和过期时间，或精确删除条目。此页仅供有插件页面权限的管理员使用。插件会在新的档案提取事件中记录最近群 ID、群名称和用户昵称；旧条目在下一次相关消息处理后补齐，无法从历史数据恢复的群名会继续显示会话 ID。关闭 `user_profile.enabled` 后仍可查看、修改和删除旧条目。升级前按用户共享的 3.2.0 档案，会在对应聊天首次读取时，根据记录的 `source_session_id` 迁移到原聊天，不会复制到其他聊天；切回 `user` 模式不会自动反向合并。

`/anam profile` 查看当前用户的档案，`/anam profile-clear [key]` 删除指定条目或全部条目（不填 `key`）。这些命令在关闭档案功能后仍可用于查看或删除已经保存的数据。群聊中查看档案会公开回复，请在私聊中使用。`/anam forget <id>` 是管理员按 ID 删除普通记忆的命令；启用 Agent 删除工具后，模型也可在用户明确请求时按 ID 删除。命令、Dashboard 批量删除与 Agent 工具这三条显式删除路径都会清理来源于该记忆的档案条目。

## 图记忆与原子化

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `graph_memory.enabled` | `true` | 启用图谱路线检索 |
| `graph_memory.document_route_weight` | `0.65` | 文档路权重 |
| `graph_memory.graph_route_weight` | `0.35` | 图路权重 |
| `graph_memory.cross_route_bonus` | `0.08` | 同时命中文档路和图路时的加分 |
| `graph_memory.expansion_hops` | `1` | 图谱邻居扩展跳数 |
| `graph_memory.dynamic_route_weighting` | `true` | 根据查询意图动态调整路由权重 |
| `graph_memory.atom_enabled` | `true` | 启用记忆原子化 |
| `graph_memory.max_edge_entries_per_memory` | `0` | 单条记忆最多写入多少条关系（edge）索引条目，`0` 表示不限制。图谱条目是数据库体积的主要来源，长期运行的大库建议设为 `12`–`24` |

关系型问题较多时，可以提高图路权重或把 `expansion_hops` 调到 `2`。如果你的数据库很大，二跳扩展会增加查询开销，建议先观察 WebUI 召回调试结果。

## 备份、迁移与清理

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `migration_settings.auto_migrate` | `true` | 启动时自动迁移旧数据库 |
| `migration_settings.create_backup` | `true` | 迁移前自动备份 |
| `migration_settings.auto_import_legacy` | `true` | 首次启动且本插件数据目录为空时，自动从旧插件目录导入数据（等价于自动执行一次 `/anam migrate exec`） |
| `migration_settings.legacy_plugin_name` | `astrbot_plugin_livingmemory` | 旧插件的数据目录名。改过旧插件目录名时才需要修改 |
| `backup_settings.max_keep` | `2` | 自动备份最多保留份数，超出后按时间从旧到新删除 |
| `backup_settings.max_total_size_mb` | `1024` | 备份目录总体积上限（MB），超出后继续删除最旧备份 |
| `backup_settings.skip_if_larger_than_mb` | `512` | 数据库超过该体积（MB）时跳过自动备份，`0` 表示不跳过 |
| `backup_settings.enabled` | `true` | 每日自动备份数据库 |
| `backup_settings.keep_days` | `7` | 自动备份保留天数 |
| `forgetting_agent.auto_cleanup_enabled` | `true` | 每日清理久远且低重要性记忆 |
| `forgetting_agent.auto_archived_enabled` | `false` | 将清理候选归档并移出检索索引，而非永久删除 |
| `forgetting_agent.cleanup_days_threshold` | `30` | 进入清理候选的天数 |
| `forgetting_agent.cleanup_importance_threshold` | `0.3` | 清理候选的重要性阈值 |

生产使用建议保持备份和迁移备份开启。启用自动归档后，原始文档仍可在 Dashboard 查看和恢复，恢复时会重新生成 Embedding 并重建 BM25、图谱和记忆原子索引。

当 `migration_settings.create_backup` 开启时，备份失败会中止迁移；迁移失败会尝试恢复备份并中止启动。每日衰减失败不会记为今日已完成，写入整批回滚以便重试；衰减只更新重要性和访问计数，保留并发访问时间等其他元数据。

版本变更备份只有所有文件与 SQLite 快照完整成功后才发布。磁盘不足、复制或校验失败时保留旧版本标记，下次启动重试；已有健康备份不会被重试覆盖。显式关闭备份或超过配置体积上限时仍按跳过策略记录版本。

`migration_settings` 只负责本插件数据库的结构升级，即启动时把旧版本的库升级到当前 schema。它与从旧插件 LivingMemory 搬运数据的 `/anam migrate` 是两件不同的事，后者见[命令速查](/commands)。

## 存储维护

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `storage_maintenance.auto_prune_write_ops` | `true` | 每日维护时自动裁剪写操作日志表 |
| `storage_maintenance.write_ops_keep_days` | `7.0` | 已完成写操作日志的保留天数 |
| `storage_maintenance.write_ops_keep_max` | `2000` | 已完成写操作日志的保留条数上限，超出按时间裁剪 |
| `storage_maintenance.write_ops_failed_keep_days` | `30.0` | 失败写操作日志的保留天数，保留更久便于排查 |
| `storage_maintenance.daily_vacuum` | `false` | 每日维护时执行 SQLite `VACUUM`。默认关闭 |
| `storage_maintenance.graph_prune_orphans` | `false` | 每日维护时清理图谱孤儿节点、边与条目 |
| `storage_maintenance.sqlite_busy_timeout_seconds` | `30.0` | SQLite 遇到其他写入时每个连接等待锁的最长时间（范围 `1–300`） |
| `storage_maintenance.sqlite_lock_retries` | `4` | 访问时间这类非关键写入遇到锁冲突后的额外重试次数（范围 `0–10`） |
| `storage_maintenance.sqlite_lock_retry_delay_seconds` | `0.1` | 锁冲突重试的初始指数退避时间，后续最多退避到 2 秒（范围 `0.01–2`） |

写操作日志（`memory_write_ops`）记录每次记忆写入的完整载荷，用于崩溃恢复与幂等重放。它只在写入过程中有价值，完成后即可裁剪；实测一个运行 70 天的库里这张表占了 24MB。

`daily_vacuum` 默认关闭是刻意的：`VACUUM` 需要与数据库等大的临时空间，并会在执行期间持有写锁。低内存或磁盘紧张的机器请保持关闭，改为在需要回收空间时手动执行 `/anam vacuum`。

`graph_prune_orphans` 默认关闭，因为正常运行时不应产生孤儿数据。如果曾经手动删除过记忆或中断过重建，可以先用 `/anam vacuum` 观察，再决定是否常开。

Anamnesis 的记忆存储连接现在统一使用 WAL、忙等待和有界重试；访问时间更新还使用独立连接，避免回滚正在进行的多步记忆写入。通常保持上述默认值即可。只有在同一数据库被其他进程长期占用时，才需要提高 `sqlite_busy_timeout_seconds`；重试参数主要用于排查极端锁竞争。

## 记忆库整合

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `memory_consolidation.enabled` | `false` | 是否启用记忆库定期整合 |
| `memory_consolidation.trigger` | `daily` | 触发方式：`daily`=每日定时，`reflection`=每次反思时顺带检查 |
| `memory_consolidation.granularity` | `session` | 聚合粒度：`session`=同一会话，`semantic`=跨会话语义聚类 |
| `memory_consolidation.keep_original` | `archive` | 整合后旧记忆处理：`archive`=归档保留，`delete`=直接删除 |
| `memory_consolidation.min_memories_per_group` | `3` | 每组至少多少条记忆才触发整合 |
| `memory_consolidation.min_age_days` | `7` | 只整合创建早于该天数的记忆 |
| `memory_consolidation.max_importance` | `0.5` | 只整合重要度低于该值的记忆 |
| `memory_consolidation.max_groups_per_run` | `5` | 每次运行最多整合的组数 |
| `memory_consolidation.semantic_similarity_threshold` | `0.7` | 语义聚类模式下的最小相似度 |
| `memory_consolidation.max_candidates` | `500` | 单次运行最多读取的候选记忆条数，防止大库一次性载入过多数据 |
| `memory_consolidation.max_group_size` | `10` | 单组最多包含的记忆条数，超出会均分切分为多组 |
| `memory_consolidation.min_run_interval_hours` | `6.0` | 两次整合之间的最小间隔（小时），`trigger=reflection` 时用于冷却 |
| `memory_consolidation.merge_input_char_budget` | `12000` | 送入合并提示词的总字符预算，超出时按比例截断单条记忆 |

记忆整合从源头控制记忆库规模：把零散的低价值记忆聚合、整理、总结为更精炼的一条，避免注入时硬截断带来的信息损失。整合结果写入新记忆，旧记忆按 `keep_original` 归档或删除。`trigger=reflection` 时带 6 小时冷却，不会每条消息都触发。

两种粒度都保留存储作用域、人格与真实来源会话的边界。整合会保留已有原文，提交前核实来源仍未改变且写入完成；被输入预算截断的来源不会归档或删除，全部来源都截断时取消该组整合。

## 索引重建调优

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `index_rebuild_settings.batch_size` | `50` | 每批读取的记忆条数 |
| `index_rebuild_settings.embedding_batch_size` | `8` | 单次 Embedding 请求包含的文本数量 |
| `index_rebuild_settings.tasks_limit` | `1` | Embedding 并发上限 |
| `index_rebuild_settings.max_retries` | `5` | 单批失败重试次数 |
| `index_rebuild_settings.request_delay` | `5.0` | Embedding 请求间隔 |
| `index_rebuild_settings.max_failure_ratio` | `0.02` | 允许失败比例 |

如果遇到 API 限流，优先增大 `request_delay`，再降低 `embedding_batch_size`。不要盲目提高并发，索引重建更看重稳定完成。
