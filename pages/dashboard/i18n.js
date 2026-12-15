/* global localStorage, URLSearchParams, CustomEvent */

(() => {
  // localStorage 命名空间：与 app.js 共用 "anamnesis:" 前缀，避免与
  // Dashboard 或其他插件页面的键撞车（页面直接打开、非沙箱 iframe 时会同源）。
  const STORAGE_PREFIX = "anamnesis:";
  const LANG_KEY = STORAGE_PREFIX + "lang";
  const SUPPORTED = ["zh", "en", "ru"];
  let urlLanguageOverride = false;

  const MSG = {
    "settings.advanced": {"zh":"高级设置","en":"Advanced","ru":"Расширенные"},
    "settings.modified": {"zh":"非默认项","en":"Non-default","ru":"Изменённые"},
    "settings.category": {"zh":"分类","en":"Category","ru":"Категория"},
    "settings.allCategories": {"zh":"全部分类","en":"All categories","ru":"Все категории"},
    "diag.tabTraces": {"zh": "召回追踪", "en": "Traces", "ru": "Трассировки"},
    "diag.tabChannels": {"zh": "群聊与频道", "en": "Groups & channels", "ru": "Группы и каналы"},
    "diag.currentMessage": {"zh": "插件 · 当前消息只读", "en": "Plugin · Live read", "ru": "Плагин · Сообщение"},
    "diag.background": {"zh": "插件 · 指定会话只读", "en": "Plugin · Scheduled read", "ru": "Плагин · Фоновый чат"},
    "diag.tabExternal": {"zh": "插件联动与 API", "en": "Plugins & API", "ru": "Плагины и API"},
    "diag.tabUsage": {"zh": "LLM 用量", "en": "LLM usage", "ru": "Использование LLM"},
    "diag.loading": {"zh": "正在加载…", "en": "Loading…", "ru": "Загрузка…"},
    "diag.loadFailed": {"zh": "加载失败", "en": "Failed to load", "ru": "Не удалось загрузить"},
    "diag.empty": {"zh": "暂无数据", "en": "No data", "ru": "Нет данных"},
    "diag.time": {"zh": "时间", "en": "Time", "ru": "Время"},
    "diag.scope": {"zh": "会话/作用域", "en": "Scope", "ru": "Область"},
    "diag.duration": {"zh": "耗时", "en": "Duration", "ru": "Длительность"},
    "diag.limit": {"zh": "条数", "en": "Limit", "ru": "Лимит"},
    "diag.sessionOptional": {"zh": "会话过滤（可选）", "en": "Session filter (optional)", "ru": "Фильтр сессии (опц.)"},
    "diag.recorderOn": {"zh": "追踪已开启", "en": "Trace recorder on", "ru": "Запись трассировок включена"},
    "diag.recorderOff": {"zh": "追踪未开启", "en": "Trace recorder off", "ru": "Запись трассировок выключена"},
    "diag.records": {"zh": "记录 {0} 条", "en": "{0} records", "ru": "Записей: {0}"},
    "diag.persistOff": {"zh": "仅内存", "en": "Memory only", "ru": "Только память"},
    "diag.traceDisabled": {"zh":"可在高级设置中搜索 recall_engine.trace_enabled 并启用召回追踪，保存后重载插件。","en":"Enable recall_engine.trace_enabled in Advanced settings, save and reload the plugin.","ru":"Включите recall_engine.trace_enabled в расширенных настройках, сохраните и перезагрузите плагин."},
    "diag.tracesEmpty": {"zh": "暂无追踪记录。产生召回后再次刷新。", "en": "No traces yet. Refresh after a recall runs.", "ru": "Трассировок пока нет. Обновите после поиска."},
    "diag.detail": {"zh": "追踪详情", "en": "Trace detail", "ru": "Детали трассировки"},
    "diag.lineageTitle": {"zh": "记忆溯源 #{0}", "en": "Memory lineage #{0}", "ru": "Источники записи №{0}"},
    "diag.memoryId": {"zh": "记忆 ID", "en": "Memory ID", "ru": "ID памяти"},
    "diag.lineageSearch": {"zh": "查看来源", "en": "View source", "ru": "Источник"},
    "diag.summary": {"zh": "摘要", "en": "Summary", "ru": "Сводка"},
    "diag.importance": {"zh": "重要性", "en": "Importance", "ru": "Важность"},
    "diag.status": {"zh": "状态", "en": "Status", "ru": "Статус"},
    "diag.createdAt": {"zh": "创建时间", "en": "Created", "ru": "Создано"},
    "diag.sources": {"zh": "来源消息", "en": "Source messages", "ru": "Исходные сообщения"},
    "diag.window": {"zh": "窗口", "en": "Window", "ru": "Окно"},
    "diag.supersedes": {"zh": "版本关联", "en": "Revisions", "ru": "Версии"},
    "diag.graphSummary": {"zh": "图谱摘要", "en": "Graph summary", "ru": "Сводка графа"},
    "diag.graphCounts": {"zh": "节点 {0} · 关系 {1}", "en": "{0} nodes · {1} edges", "ru": "узлов: {0} · связей: {1}"},
    "diag.traceHits": {"zh": "命中该记忆的追踪", "en": "Traces hitting this memory", "ru": "Трассировки с этой памятью"},
    "diag.channelsEmpty": {"zh": "没有找到活跃记忆。", "en": "No active memories found.", "ru": "Активные записи не найдены."},
    "diag.platform": {"zh": "平台", "en": "Platform", "ru": "Платформа"},
    "diag.channelId": {"zh": "群号或频道 ID", "en": "Group or channel ID", "ru": "ID группы или канала"},
    "diag.memoryCount": {"zh": "记忆数", "en": "Memories", "ru": "Памяти"},
    "diag.latest": {"zh": "最近写入", "en": "Latest write", "ru": "Последняя запись"},
    "diag.groupRecords": {"zh": "{0} 的活跃记忆", "en": "Active memories in {0}", "ru": "Активные записи в {0}"},
    "diag.back": {"zh": "返回列表", "en": "Back to list", "ru": "К списку"},
    "diag.preview": {"zh": "内容预览", "en": "Preview", "ru": "Предпросмотр"},
    "diag.groupRecordsEmpty": {"zh": "该频道暂无记忆。", "en": "No memories in this channel.", "ru": "В этом канале нет памятей."},
    "diag.name": {"zh": "名称", "en": "Name", "ru": "Имя"},
    "diag.mode": {"zh": "模式", "en": "Mode", "ru": "Режим"},
    "diag.audit": {"zh": "最近审计（50 条）", "en": "Recent audit (50)", "ru": "Аудит (50)"},
    "diag.action": {"zh": "动作", "en": "Action", "ru": "Действие"},
    "diag.auditEmpty": {"zh": "暂无审计记录。", "en": "No audit records yet.", "ru": "Записей аудита пока нет."},
    "diag.usageCalls": {"zh": "调用次数", "en": "Calls", "ru": "Вызовы"},
    "diag.usageInput": {"zh": "输入 token", "en": "Input tokens", "ru": "Входные токены"},
    "diag.usageOutput": {"zh": "输出 token", "en": "Output tokens", "ru": "Выходные токены"},
    "diag.usageTotal": {"zh": "总 token", "en": "Total tokens", "ru": "Всего токенов"},
    "diag.usageEstimated": {"zh": "估算调用", "en": "Estimated calls", "ru": "Оценочные вызовы"},
    "diag.usageFallback": {"zh": "回退次数", "en": "Fallbacks", "ru": "Резервные вызовы"},
    "diag.provider": {"zh": "模型提供商", "en": "Provider", "ru": "Провайдер"},
    "diag.usageProviders": {"zh": "模型提供商分布", "en": "Provider distribution", "ru": "Распределение провайдеров"},
    "diag.usageFallbackChain": {"zh": "备用提供商顺序", "en": "Fallback chain", "ru": "Цепочка резерва"},
    "diag.usageTimeout": {"zh": "单个提供商超时", "en": "Per-provider timeout", "ru": "Тайм-аут провайдера"},
    "diag.seconds": {"zh": "{0} 秒", "en": "{0}s", "ru": "{0} с"},
    "diag.usageEmpty": {"zh": "暂无用量数据。", "en": "No usage data yet.", "ru": "Данных об использовании пока нет."},
    "diag.manageGrants": {"zh": "管理授权", "en": "Manage grants", "ru": "Управление доступом"},
    "diag.grantId": {"zh": "授权 ID", "en": "Grant ID", "ru": "ID доступа"},
    "diag.channel": {"zh": "群名或频道", "en": "Group or channel", "ru": "Группа или канал"},
    "diag.usageHint": {"zh": "仅统计本次加载插件以来记忆处理器成功完成的调用。提供商未返回用量时会估算 Token 数。", "en": "Successful memory processor calls since the plugin loaded. Token counts are estimated when the provider omits usage.", "ru": "Успешные вызовы обработчика памяти с момента загрузки плагина. При отсутствии данных о расходе токены оцениваются."},
    "diag.persona": {"zh": "人格 ID", "en": "Persona ID", "ru": "ID персоны"},
    "diag.selectTrace": {"zh": "点击时间查看详情，点击记忆编号查看来源。", "en": "Select a time to inspect a trace, then a memory ID to see its source.", "ru": "Нажмите на время для просмотра трассировки, затем на ID записи для просмотра источника."},
    "diag.strategy": {"zh": "召回策略", "en": "Recall strategy", "ru": "Стратегия поиска"},
    "diag.chars": {"zh": "{0} 字符", "en": "{0} characters", "ru": "Символов: {0}"},
    "diag.imageCount": {"zh": "图片说明数", "en": "Image captions", "ru": "Подписи изображений"},
    "diag.episodes": {"zh": "片段 ID", "en": "Episode IDs", "ru": "ID эпизодов"},
    "diag.timeRange": {"zh": "时间范围", "en": "Time range", "ru": "Период"},
    "diag.invalidMemoryId": {"zh": "请输入有效的正整数记忆编号。", "en": "Enter a positive integer memory ID.", "ru": "Введите положительный целочисленный ID записи."},
    "diag.previous": {"zh": "上一条记忆", "en": "Previous memory", "ru": "Предыдущая запись"},
    "diag.parent": {"zh": "上级记忆", "en": "Parent memory", "ru": "Родительская запись"},
    "diag.related": {"zh": "关联记忆", "en": "Related memories", "ru": "Связанные записи"},
    "diag.consolidated": {"zh": "整合来源", "en": "Consolidated from", "ru": "Источники объединения"},
    "diag.supersededBy": {"zh": "替代此记忆", "en": "Replaced by", "ru": "Заменено на"},
    "nav.diagnostics": {"zh":"诊断","en":"Diagnostics","ru":"Диагностика"},
    "profile.filterGroup": {"zh":"按群聊筛选","en":"Filter by group","ru":"Фильтр по группе"},
    "profile.clearGroup": {"zh":"清除群聊","en":"Clear group","ru":"Сбросить группу"},
    "graph.mode": {"zh":"图谱视图","en":"Graph view","ru":"Вид графа"},
    "graph.view3d": {"zh":"三维知识星图","en":"3D knowledge graph","ru":"Трёхмерный граф знаний"},
    "graph.resetCamera": {"zh":"重置视角","en":"Reset view","ru":"Сбросить вид"},
    "graph.nodeList": {"zh":"节点列表","en":"Nodes","ru":"Список узлов"},
    "graph.findNode": {"zh":"搜索节点名称、类型或编号","en":"Find by name, type or ID","ru":"Поиск по имени, типу или ID"},
    "graph.moreNodes": {"zh":"更多节点","en":"More nodes","ru":"Ещё узлы"},
    "graph.pause": {"zh":"暂停运转","en":"Pause motion","ru":"Пауза"},
    "graph.resume": {"zh":"继续运转","en":"Resume motion","ru":"Продолжить"},
    "graph.allRelations": {"zh":"全部关系","en":"All relations","ru":"Все связи"},
    "graph.spaceError": {"zh":"3D 星图加载失败，已恢复 2D。请检查 WebGL 支持或重新打开插件页面。","en":"3D unavailable. Restored 2D. Check WebGL or reopen the plugin page.","ru":"Режим 3D недоступен. Восстановлен 2D. Проверьте WebGL или заново откройте страницу."},
    "theme.title": {"zh":"外观与主题","en":"Appearance & themes","ru":"Внешний вид и темы"},
    "theme.basic": {"zh":"主题","en":"Theme","ru":"Тема"},
    "theme.extra": {"zh":"高级","en":"Advanced","ru":"Дополнительно"},
    "theme.style": {"zh":"视觉风格","en":"Visual style","ru":"Стиль"},
    "skin.pink": {"zh":"粉色猫咪","en":"Pink Cat","ru":"Розовая кошка"},
    "skin.macos": {"zh":"macOS 26 · 液态玻璃","en":"macOS 26 · Liquid Glass","ru":"macOS 26 · Стекло"},
    "skin.lightstudio": {"zh":"Studio · 轻盈","en":"Studio · Air","ru":"Studio · Лёгкость"},
    "skin.paper": {"zh":"Paper · 书页","en":"Paper","ru":"Бумага"},
    "skin.terminal": {"zh":"Terminal · 终端","en":"Terminal","ru":"Терминал"},
    "skin.ink": {"zh":"Ink · 墨屿","en":"Ink","ru":"Тушь"},
    "theme.mode": {"zh":"明暗模式","en":"Color scheme","ru":"Режим"},
    "theme.system": {"zh":"自动","en":"Auto","ru":"Авто"},
    "theme.light": {"zh":"浅色","en":"Light","ru":"Светлый"},
    "theme.dark": {"zh":"深色","en":"Dark","ru":"Тёмный"},
    "theme.accent": {"zh":"强调色","en":"Accent","ru":"Акцент"},
    "theme.customColor": {"zh":"自定义颜色","en":"Custom color","ru":"Задать цвет"},
    "theme.default": {"zh":"默认","en":"Default","ru":"По умолчанию"},
    "theme.wallpaper": {"zh":"壁纸","en":"Wallpaper","ru":"Обои"},
    "theme.aurora": {"zh":"极光","en":"Aurora","ru":"Сияние"},
    "theme.dusk": {"zh":"黄昏","en":"Dusk","ru":"Закат"},
    "theme.forest": {"zh":"森林","en":"Forest","ru":"Лес"},
    "theme.graphite": {"zh":"石墨","en":"Graphite","ru":"Графит"},
    "theme.none": {"zh":"无壁纸","en":"None","ru":"Нет"},
    "theme.image": {"zh":"本地图片","en":"Local image","ru":"Своё изображение"},
    "theme.glass": {"zh":"玻璃强度","en":"Glass strength","ru":"Прозрачность"},
    "theme.radius": {"zh":"圆角","en":"Corners","ru":"Углы"},
    "theme.sharp": {"zh":"直角","en":"Square","ru":"Прямые"},
    "theme.round": {"zh":"圆润","en":"Rounded","ru":"Скруглённые"},
    "theme.density": {"zh":"界面密度","en":"Density","ru":"Плотность"},
    "theme.compact": {"zh":"紧凑","en":"Compact","ru":"Компактно"},
    "theme.spacious": {"zh":"宽松","en":"Spacious","ru":"Свободно"},
    "theme.font": {"zh":"字体","en":"Font","ru":"Шрифт"},
    "theme.serif": {"zh":"衬线","en":"Serif","ru":"С засечками"},
    "theme.mono": {"zh":"等宽","en":"Mono","ru":"Моноширинный"},
    "theme.css": {"zh":"自定义 CSS","en":"Custom CSS","ru":"Свой CSS"},
    "theme.local": {"zh":"主题只保存在此浏览器中。导出文件包含自定义样式，不含本地壁纸。","en":"Preferences stay in this browser. Exports include CSS but omit local images.","ru":"Настройки хранятся в браузере. Экспорт включает CSS без локальных обоев."},
    "theme.export": {"zh":"导出主题","en":"Export theme","ru":"Экспорт"},
    "theme.import": {"zh":"导入主题","en":"Import theme","ru":"Импорт"},
    "theme.reset": {"zh":"恢复默认","en":"Reset appearance","ru":"Сбросить"},
    "theme.imported": {"zh":"已导入主题。请先检查 CSS，再手动应用。","en":"Theme imported. Review CSS before applying it.","ru":"Тема импортирована. Проверьте CSS перед применением."},
    "theme.badFile": {"zh":"无法读取文件，请选择有效的主题 JSON 或 JPG、PNG、WebP 图片。","en":"Select a valid theme JSON or JPEG, PNG or WebP image.","ru":"Выберите файл JSON темы или изображение JPEG, PNG или WebP."},
    "theme.sessionOnly": {"zh":"浏览器存储不可用，本次设置仅在当前页面生效。","en":"Storage unavailable. Changes apply only to this page.","ru":"Хранилище недоступно. Изменения действуют до закрытия страницы."},
    "theme.applyCss": {"zh":"应用样式","en":"Apply CSS","ru":"Применить CSS"},
    "nav.runtime": {"zh":"运行管理","en":"Runtime","ru":"Работа"},
    "skin.label": {"zh":"界面皮肤","en":"Interface skin","ru":"Оформление"},
    "skin.archive": {"zh":"档案馆","en":"Archive","ru":"Архив"},
    "skin.studio": {"zh":"清爽工作室","en":"Studio","ru":"Студия"},
    "common.yes": {"zh":"是","en":"Yes","ru":"Да"},
    "common.no": {"zh":"否","en":"No","ru":"Нет"},
    "merge.button": {"zh":"合并选中记忆","en":"Merge selected memories","ru":"Объединить выбранные записи"},
    "runtime.summaryTitle": {"zh":"会话记忆整理","en":"Summarize a conversation","ru":"Сводка беседы"},
    "runtime.summaryHint": {"zh":"为指定会话启动整理任务，实时查看窗口进度。","en":"Start a summary for one conversation and watch window progress.","ru":"Запустите сводку беседы и следите за обработкой фрагментов."},
    "runtime.session": {"zh":"完整会话来源 ID","en":"Full session origin ID","ru":"Полный ID источника сессии"},
    "runtime.messageCount": {"zh":"最近消息数（留空整理未总结内容）","en":"Recent message count (blank: unsummarized messages)","ru":"Число последних сообщений (пусто: новые несводимые сообщения)"},
    "runtime.messageCountHint": {"zh":"2–10000 条","en":"2–10,000","ru":"2–10 000"},
    "runtime.startSummary": {"zh":"开始整理","en":"Start summary","ru":"Запустить сводку"},
    "runtime.sessionRequired": {"zh":"请输入完整会话来源 ID。","en":"Enter the full session origin ID.","ru":"Укажите полный ID источника сессии."},
    "runtime.messageCountInvalid": {"zh":"消息数需为 2–10000 之间的整数。","en":"Message count must be an integer from 2 to 10,000.","ru":"Число сообщений должно быть целым от 2 до 10 000."},
    "runtime.noJobCreated": {"zh":"未创建整理任务。","en":"No summary job was created.","ru":"Задача сводки не создана."},
    "runtime.requestResult": {"zh":"任务未启动：","en":"Task was not started:","ru":"Задача не запущена:"},
    "runtime.stage": {"zh":"阶段","en":"Stage","ru":"Этап"},
    "runtime.windowProgress": {"zh":"已完成 {0}/{1} 个窗口","en":"{0}/{1} windows complete","ru":"Завершено фрагментов: {0}/{1}"},
    "runtime.createdMemories": {"zh":"生成记忆 ID","en":"Created memory IDs","ru":"ID созданных записей"},
    "runtime.running": {"zh":"正在处理","en":"In progress","ru":"Выполняется"},
    "runtime.noJobs": {"zh":"暂无整理任务。","en":"No summary jobs yet.","ru":"Задач сводки пока нет."},
    "runtime.status.queued": {"zh":"排队中","en":"Queued","ru":"В очереди"},
    "runtime.status.running": {"zh":"进行中","en":"Running","ru":"Выполняется"},
    "runtime.status.completed": {"zh":"已完成","en":"Completed","ru":"Завершено"},
    "runtime.status.partial": {"zh":"部分完成","en":"Partially completed","ru":"Завершено частично"},
    "runtime.status.failed": {"zh":"失败","en":"Failed","ru":"Ошибка"},
    "runtime.status.interrupted": {"zh":"已中断","en":"Interrupted","ru":"Прервано"},
    "runtime.status.cancelled": {"zh":"已取消","en":"Cancelled","ru":"Отменено"},
    "runtime.status.skipped": {"zh":"已跳过","en":"Skipped","ru":"Пропущено"},
    "runtime.status.busy": {"zh":"已有任务运行","en":"A job is already running","ru":"Задача уже выполняется"},
    "runtime.status.unknown": {"zh":"未知状态：{0}","en":"Unknown status: {0}","ru":"Неизвестный статус: {0}"},
    "runtime.serviceTitle": {"zh":"只读服务授权","en":"Read only service grants","ru":"Доступ к службе чтения"},
    "runtime.serviceHint": {"zh":"令牌只显示一次；授权仅覆盖指定会话和人格。","en":"Tokens appear once. Each grant is limited to one session and persona.","ru":"Токен показывается один раз. Доступ ограничен сессией и персоной."},
    "runtime.serviceReady": {"zh":"服务可用","en":"Service ready","ru":"Служба готова"},
    "runtime.serviceOff": {"zh":"服务未就绪","en":"Service unavailable","ru":"Служба недоступна"},
    "runtime.serviceAvailable": {"zh":"宿主提供服务接口","en":"Host service API","ru":"API службы хоста"},
    "runtime.serviceEnabled": {"zh":"插件配置已启用","en":"Enabled in plugin settings","ru":"Включено в настройках"},
    "runtime.serviceRegistered": {"zh":"服务已注册","en":"Service registered","ru":"Служба зарегистрирована"},
    "runtime.origin": {"zh":"完整来源会话 ID","en":"Full origin session ID","ru":"Полный ID исходной сессии"},
    "runtime.persona": {"zh":"人格 ID（必填）","en":"Persona ID (required)","ru":"ID персоны (обязательно)"},
    "runtime.grantLabel": {"zh":"备注（可选）","en":"Label (optional)","ru":"Метка (необязательно)"},
    "runtime.lifetime": {"zh":"有效天数（1–365）","en":"Lifetime in days (1–365)","ru":"Срок в днях (1–365)"},
    "runtime.background": {"zh":"允许后台读取（无当前消息事件）","en":"Allow background reads (without a live message event)","ru":"Разрешить фоновое чтение (без активного события)"},
    "runtime.issueGrant": {"zh":"签发只读授权","en":"Issue read only grant","ru":"Выдать доступ на чтение"},
    "runtime.grantUnavailable": {"zh":"只读服务尚未启用或注册。","en":"The read only service is not enabled and registered.","ru":"Служба чтения не включена или не зарегистрирована."},
    "runtime.originInvalid": {"zh":"请输入有效的完整来源 ID，不支持通配符。","en":"Enter a full origin ID. Wildcards are not supported.","ru":"Укажите полный ID источника. Шаблоны не поддерживаются."},
    "runtime.personaRequired": {"zh":"请输入有效的人格 ID。","en":"Enter a valid persona ID.","ru":"Укажите корректный ID персоны."},
    "runtime.lifetimeInvalid": {"zh":"有效期需为 1–365 天。","en":"Lifetime must be 1–365 days.","ru":"Срок должен составлять от 1 до 365 дней."},
    "runtime.grantsTitle": {"zh":"当前授权","en":"Current grants","ru":"Текущие разрешения"},
    "runtime.noGrants": {"zh":"没有有效授权。","en":"No active grants.","ru":"Нет активных разрешений."},
    "runtime.unnamedGrant": {"zh":"未命名授权","en":"Untitled grant","ru":"Без названия"},
    "runtime.revoke": {"zh":"撤销","en":"Revoke","ru":"Отозвать"},
    "runtime.expires": {"zh":"到期时间","en":"Expires","ru":"Истекает"},
    "runtime.tokenTitle": {"zh":"授权令牌（仅此一次）","en":"Grant token (shown once)","ru":"Токен доступа (показан один раз)"},
    "runtime.tokenHint": {"zh":"请立即复制并妥善保存。关闭后页面不会再次显示此令牌。","en":"Copy and store it now. This page will not show it again after closing.","ru":"Скопируйте и сохраните токен сейчас. После закрытия он больше не появится."},
    "runtime.copyToken": {"zh":"复制令牌","en":"Copy token","ru":"Копировать токен"},
    "runtime.tokenCopied": {"zh":"已复制","en":"Copied","ru":"Скопировано"},
    "runtime.tracesTitle": {"zh":"记忆召回追踪","en":"Memory recall traces","ru":"Трассировка поиска памяти"},
    "runtime.tracesHint": {"zh":"展示候选、实际注入 ID、召回策略与错误；默认不展示查询正文。","en":"Shows candidates, injected IDs, strategy and errors. Query text is hidden.","ru":"Кандидаты, внедрённые ID, стратегия и ошибки. Текст запроса скрыт."},
    "runtime.traceSession": {"zh":"按会话筛选（可选）","en":"Filter by session (optional)","ru":"Фильтр по сессии (необязательно)"},
    "runtime.loadTraces": {"zh":"重新查询","en":"Load traces","ru":"Загрузить трассировки"},
    "runtime.noTraces": {"zh":"暂无召回追踪。","en":"No recall traces yet.","ru":"Трассировок пока нет."},
    "runtime.none": {"zh":"无","en":"None","ru":"Нет"},
    "runtime.candidates": {"zh":"候选记忆","en":"Candidates","ru":"Кандидаты"},
    "runtime.injected": {"zh":"实际注入","en":"Injected","ru":"Внедрено"},
    "runtime.followups": {"zh":"上下文续接 ID","en":"Follow up IDs","ru":"ID продолжения контекста"},
    "runtime.inputLength": {"zh":"输入/检索字符数","en":"Input/query chars","ru":"Символов входа/запроса"},
    "runtime.elapsed": {"zh":"耗时","en":"Elapsed","ru":"Время"},
    "runtime.injectionMethod": {"zh":"注入方式","en":"Injection method","ru":"Способ внедрения"},
    "runtime.reason": {"zh":"原因","en":"Reason","ru":"Причина"},
    "runtime.errorType": {"zh":"错误类型","en":"Error type","ru":"Тип ошибки"},
    "runtime.imageCaptions": {"zh":"图片说明 {0} 条","en":"{0} image captions","ru":"Подписей изображений: {0}"},
    "runtime.strategy.current": {"zh":"当前查询","en":"Current query","ru":"Текущий запрос"},
    "runtime.strategy.image": {"zh":"图片说明","en":"Image caption","ru":"Подпись изображения"},
    "runtime.strategy.followup": {"zh":"上下文续接","en":"Follow up continuity","ru":"Продолжение контекста"},
    "runtime.strategy.unknown": {"zh":"未分类策略","en":"Unclassified strategy","ru":"Неизвестная стратегия"},
    "shell.navigation": {"zh": "工作区导航", "en": "Workspace navigation", "ru": "Навигация"},
    "shell.openNavigation": {"zh": "打开导航", "en": "Open navigation", "ru": "Открыть навигацию"},
    "shell.closeNavigation": {"zh": "关闭导航", "en": "Close navigation", "ru": "Закрыть навигацию"},
    "shell.expandSidebar": {"zh": "展开侧栏", "en": "Expand sidebar", "ru": "Развернуть панель"},
    "shell.collapseSidebar": {"zh": "收起侧栏", "en": "Collapse sidebar", "ru": "Свернуть панель"},
    "shell.workspace": {"zh": "记忆档案馆", "en": "Memory archive", "ru": "Архив памяти"},
    "shell.focus": {"zh": "专注", "en": "Focus", "ru": "Фокус"},
    "shell.exitFocus": {"zh": "退出专注", "en": "Exit focus", "ru": "Выйти из фокуса"},
    "shell.filters": {"zh": "筛选", "en": "Filters", "ru": "Фильтры"},
    "shell.transfer": {"zh": "导入与导出", "en": "Import / export", "ru": "Импорт / экспорт"},
    "shell.batchActions": {"zh": "批量操作", "en": "Selection actions", "ru": "Действия с выбором"},
    "shell.graphFocus": {"zh": "范围与定位", "en": "Scope & focus", "ru": "Область и фокус"},
    "shell.recallOptions": {"zh": "检索选项", "en": "Recall options", "ru": "Параметры поиска"},
    "shell.maintenance": {"zh": "维护工具", "en": "Maintenance", "ru": "Обслуживание"},
    "shell.editorReference": {"zh": "模板说明与变量", "en": "Template reference", "ru": "Справка по шаблону"},
    "shell.help": {"zh": "使用说明", "en": "Help", "ru": "Справка"},
    "shell.profileTools": {"zh": "筛选与资料设置", "en": "Filters & profile settings", "ru": "Фильтры и настройки"},
    "nav.administration": {"zh":"管理工作台","en":"Administration","ru":"Управление"},
    "profile.ledger.pendingCount": {"zh": "{0} 条待确认变化", "en": "{0} proposed changes", "ru": "Предложено изменений: {0}"},
    "profile.ledger.alias": {"zh": "管理员备注名", "en": "Administrator label", "ru": "Имя для администратора"},
    "profile.ledger.aliasHint": {"zh": "仅修改显示名称，留空恢复昵称", "en": "Display label only; leave empty to use nickname", "ru": "Только отображаемое имя; пусто — использовать ник"},
    "profile.ledger.observedNames": {"zh": "最近记录的昵称：", "en": "Observed names:", "ru": "Замеченные имена:"},
    "profile.ledger.authority.legacy": {"zh": "既有档案 · 未经人工确认", "en": "Existing profile · not human-confirmed", "ru": "Существующий профиль · не подтверждён человеком"},
    "profile.ledger.authority.direct_user": {"zh": "用户明确自述", "en": "Explicit user statement", "ru": "Явное высказывание пользователя"},
    "profile.ledger.authority.manual": {"zh": "管理员确认", "en": "Administrator confirmed", "ru": "Подтверждено администратором"},
    "profile.ledger.locked": {"zh": "人工优先", "en": "Manual priority", "ru": "Приоритет ручной правки"},
    "profile.ledger.noQuote": {"zh": "此来源未保存原话片段", "en": "No original quote stored for this source", "ru": "Для этого источника цитата не сохранена"},
    "profile.ledger.manualEvidence": {"zh": "管理员明确确认的资料", "en": "Independently confirmed by the administrator", "ru": "Независимо подтверждено администратором"},
    "profile.ledger.inactiveEvidence": {"zh": "来源已归档或不可用", "en": "Source archived or unavailable", "ru": "Источник архивирован или недоступен"},
    "profile.ledger.proposalHint": {"zh": "这些新说法尚未替换当前资料，也不会注入对话。请核对原话后处理。", "en": "These proposals have not replaced the current profile and are not injected. Review the original evidence first.", "ru": "Эти предложения не заменяют текущий профиль и не добавляются в диалог. Сначала проверьте исходные цитаты."},
    "profile.ledger.accept": {"zh": "确认并采用", "en": "Confirm and use", "ru": "Подтвердить и применить"},
    "profile.ledger.reject": {"zh": "保留当前值", "en": "Keep current value", "ru": "Оставить текущее значение"},
    "profile.ledger.evidenceHistory": {"zh": "证据 {0} · 历史 {1}", "en": "Evidence {0} · History {1}", "ru": "Свидетельства {0} · История {1}"},
    "profile.ledger.history": {"zh": "此前的资料与处理结果", "en": "Previous values and review history", "ru": "Предыдущие значения и результаты проверки"},
    "profile.ledger.unlock": {"zh": "解除人工优先", "en": "Remove manual priority", "ru": "Снять ручной приоритет"},
    "profile.ledger.confirmTitle": {"zh": "确认档案变更", "en": "Confirm profile change", "ru": "Подтвердить изменение профиля"},
    "profile.ledger.confirm.accept": {"zh": "将采用“{0}”的新说法，并保留旧值和证据。", "en": "Use the proposed value for “{0}” and preserve its previous value and evidence.", "ru": "Применить предложенное значение «{0}», сохранив прежнее значение и свидетельства."},
    "profile.ledger.confirm.reject": {"zh": "保留“{0}”的当前值，并将这条新说法标记为未采用。", "en": "Keep the current value of “{0}” and mark this proposal as rejected.", "ru": "Оставить текущее значение «{0}» и отклонить это предложение."},
    "profile.ledger.confirm.unlock": {"zh": "解除“{0}”的人工优先。后续自动变化仍按配置进入待确认或更新。", "en": "Remove manual priority for “{0}”. Future changes follow the configured review policy.", "ru": "Снять ручной приоритет для «{0}». Будущие изменения следуют настроенной политике проверки."},
    "profile.ledger.reviewSaved": {"zh": "档案处理结果已保存", "en": "Profile review saved", "ru": "Результат проверки сохранён"},
    "profile.ledger.manualSaveHint": {"zh": "保存后该资料获得人工优先；自动提取的新说法会作为待确认变化保留。", "en": "Saving gives this value manual priority; automatic changes become proposals.", "ru": "После сохранения значение получает ручной приоритет; автоматические изменения становятся предложениями."},
    "profile.ledger.state.superseded": {"zh": "已被后续资料替代", "en": "Superseded", "ru": "Заменено"},
    "profile.ledger.state.rejected": {"zh": "未采用", "en": "Rejected", "ru": "Отклонено"},
    "profile.ledger.state.withdrawn": {"zh": "来源已删除", "en": "Source deleted", "ru": "Источник удалён"},
    "profile.ledger.state.accepted": {"zh": "已确认采用", "en": "Accepted", "ru": "Принято"},
    "profile.ledger.state.pending": {"zh": "待确认", "en": "Pending review", "ru": "Ожидает проверки"},
    "common.retry": {"zh":"重试","en":"Retry","ru":"Повторить"},
    "nav.settings": {"zh":"设置","en":"Settings","ru":"Настройки"},
    "profile.users": {"zh":"用户目录","en":"User directory","ru":"Каталог пользователей"},
    "profile.searchUsers": {"zh":"查找用户","en":"Find a user","ru":"Найти пользователя"},
    "profile.searchPh": {"zh":"昵称、用户 ID 或最近群名…","en":"Name, user ID or recent group…","ru":"Имя, ID или последняя группа…"},
    "profile.sessionPh": {"zh":"可选：来源会话 ID…","en":"Optional source session ID…","ru":"ID исходной сессии (необязательно)…"},
    "profile.unknownUser": {"zh":"未记录昵称","en":"Name unavailable","ru":"Имя неизвестно"},
    "profile.directoryCounts": {"zh":"{0} 条档案 · {1} 个来源","en":"{0} facts · {1} sources","ru":"{0} фактов · {1} источников"},
    "profile.userPage": {"zh":"第 {0} / {1} 页 · {2} 位用户","en":"Page {0}/{1} · {2} users","ru":"Стр. {0}/{1} · {2} пользователей"},
    "profile.selectUser": {"zh":"选择用户，阅读其完整档案","en":"Select a user to read their profile","ru":"Выберите пользователя для просмотра профиля"},
    "profile.recentGroup": {"zh":"最近群聊","en":"Recent group","ru":"Последняя группа"},
    "profile.allCategories": {"zh":"全部类别","en":"All categories","ru":"Все категории"},
    "profile.lifecycle": {"zh":"有效期","en":"Lifetime","ru":"Срок действия"},
    "profile.allLifecycle": {"zh":"全部条目","en":"All facts","ru":"Все факты"},
    "profile.lifecycle.stable": {"zh":"长期","en":"Long term","ru":"Долгосрочный"},
    "profile.lifecycle.temporary": {"zh":"临时","en":"Temporary","ru":"Временный"},
    "profile.lifecycle.expired": {"zh":"已过期","en":"Expired","ru":"Истёк"},
    "profile.lifecycle.suppressed": {"zh":"已停用","en":"Suppressed","ru":"Отключён"},
    "profile.noFacts": {"zh":"没有符合筛选条件的档案","en":"No facts match these filters","ru":"Нет фактов по этим фильтрам"},
    "profile.sharedSource": {"zh":"跨聊天共享","en":"Shared across chats","ru":"Общий для чатов"},
    "profile.readEdit": {"zh":"查看 / 修改","en":"Read / edit","ru":"Просмотр / изменение"},
    "profile.openSource": {"zh":"查看来源记忆 #{0}","en":"Open source memory #{0}","ru":"Открыть исходную память #{0}"},
    "profile.loadMore": {"zh":"继续加载（已显示 {0} / {1} 条）","en":"Load more ({0}/{1} shown)","ru":"Загрузить ещё (показано {0}/{1})"},
    "profile.keyLabel.nickname": {"zh":"希望使用的称呼","en":"Preferred name","ru":"Предпочитаемое имя"},
    "profile.keyLabel.name": {"zh":"姓名","en":"Name","ru":"Имя"},
    "profile.keyLabel.occupation": {"zh":"职业","en":"Occupation","ru":"Профессия"},
    "profile.keyLabel.age": {"zh":"年龄","en":"Age","ru":"Возраст"},
    "profile.keyLabel.birthday": {"zh":"生日","en":"Birthday","ru":"День рождения"},
    "profile.keyLabel.location": {"zh":"所在地","en":"Location","ru":"Местоположение"},
    "profile.keyLabel.food": {"zh":"饮食偏好","en":"Food preferences","ru":"Предпочтения в еде"},
    "profile.keyLabel.game": {"zh":"喜欢的游戏","en":"Favorite games","ru":"Любимые игры"},
    "profile.keyLabel.hobby": {"zh":"兴趣爱好","en":"Interests","ru":"Интересы"},
    "profile.keyLabel.language": {"zh":"语言偏好","en":"Language preference","ru":"Предпочитаемый язык"},
    "profile.keyLabel.style": {"zh":"交流与回答偏好","en":"Communication preferences","ru":"Предпочтения общения"},
    "profile.keyLabel.timezone": {"zh":"时区","en":"Time zone","ru":"Часовой пояс"},
    "profile.keyLabel.status": {"zh":"近期状态","en":"Recent status","ru":"Текущее состояние"},
    "settings.reloadHint": {"zh":"保存后请在 AstrBot 的插件管理中重载 Anamnesis，让新设置生效。","en":"After saving, reload Anamnesis in AstrBot plugin management to apply changes.","ru":"После сохранения перезагрузите Anamnesis в AstrBot для применения настроек."},
    "settings.hostHint": {"zh":"也可使用 AstrBot → 插件管理 → Anamnesis → 配置。","en":"You can also use AstrBot → Plugins → Anamnesis → Settings.","ru":"Также доступно: AstrBot → Плагины → Anamnesis → Настройки."},
    "settings.searchPh": {"zh":"搜索设置名称、说明或配置键…","en":"Search setting names, descriptions or keys…","ru":"Поиск по названиям, описаниям или ключам…"},
    "settings.common": {"zh":"常用设置","en":"Common settings","ru":"Частые настройки"},
    "settings.dirty": {"zh":"{0} 项未保存","en":"{0} unsaved changes","ru":"Несохранённых изменений: {0}"},
    "settings.savedReload": {"zh":"设置已保存，请在 AstrBot 重载插件后生效。","en":"Settings saved. Reload the plugin in AstrBot to apply them.","ru":"Настройки сохранены. Перезагрузите плагин в AstrBot."},
    "settings.configKey": {"zh":"配置键","en":"Config key","ru":"Ключ настройки"},
    "settings.fetchFailed": {"zh":"设置加载失败","en":"Failed to load settings","ru":"Не удалось загрузить настройки"},
    "settings.saveFailed": {"zh":"设置保存失败，修改内容已保留","en":"Save failed; your changes are preserved","ru":"Не удалось сохранить; изменения сохранены в редакторе"},
    "settings.noMatch": {"zh":"没有匹配的设置","en":"No matching settings","ru":"Нет подходящих настроек"},
    "settings.invalidNumber": {"zh":"请输入符合范围的有效数字","en":"Enter a valid number within the allowed range","ru":"Введите допустимое число"},
    "settings.invalidArray": {"zh":"请使用 JSON 数组，例如 [\"a\", \"b\"]","en":"Use a JSON array, e.g. [\"a\", \"b\"]","ru":"Используйте массив JSON, например [\"a\", \"b\"]"},
    "settings.invalidJson": {"zh":"请输入有效的 JSON","en":"Enter valid JSON","ru":"Введите корректный JSON"},
    "settings.secretUnchanged": {"zh":"留空保留已有值","en":"Leave blank to keep the existing value","ru":"Оставьте пустым для сохранения текущего значения"},
    "origin.tool": {"zh":"LLM 主动记录","en":"LLM tool","ru":"Инструмент LLM"},
    "origin.import": {"zh":"导入","en":"Imported","ru":"Импорт"},
    "origin.resummary": {"zh":"重新总结","en":"Resummarized","ru":"Повторное обобщение"},
    "origin.consolidation": {"zh":"记忆整合","en":"Consolidated","ru":"Объединено"},
    "origin.auto": {"zh":"自动记录","en":"Automatic","ru":"Автоматически"},
    "detail.origin": {"zh":"记忆来源","en":"Origin","ru":"Источник"},
    "detail.memorizeReason": {"zh":"为什么记录这条记忆","en":"Why this memory was saved","ru":"Почему сохранена эта память"},
    "detail.previousMemory": {"zh":"查看此前记忆 #{0}","en":"Open previous memory #{0}","ru":"Открыть предыдущую память #{0}"},
    "detail.locateGraph": {"zh":"在图谱中定位","en":"Locate in graph","ru":"Найти в графе"},
    "detail.relatedMemories": {"zh":"关联记忆","en":"Related memories","ru":"Связанные воспоминания"},
    "recall.fusedScore": {"zh":"综合得分","en":"Combined score","ru":"Суммарная оценка"},
    "recall.scoreRoutes": {"zh":"各检索路线得分","en":"Retrieval route scores","ru":"Оценки маршрутов поиска"},
    "system.memoryCount": {"zh":"条记忆","en":"memories","ru":"воспоминаний"},
    /* ---- Common ---- */
    "common.close":       { zh: "关闭", en: "Close", ru: "Закрыть" },
    "common.cancel":      { zh: "取消", en: "Cancel", ru: "Отмена" },
    "common.clear":       { zh: "清空", en: "Clear", ru: "Очистить" },
    "common.save":        { zh: "保存", en: "Save", ru: "Сохранить" },
    "common.refresh":     { zh: "刷新", en: "Refresh", ru: "Обновить" },
    "common.search":      { zh: "搜索", en: "Search", ru: "Поиск" },
    "common.confirm":     { zh: "确定", en: "Confirm", ru: "Подтвердить" },
    "common.loading":     { zh: "加载中...", en: "Loading...", ru: "Загрузка..." },
    "common.noData":      { zh: "暂无数据", en: "No data", ru: "Нет данных" },
    "common.unavailable": { zh: "暂不可用", en: "Unavailable", ru: "Недоступно" },
    "common.page":        { zh: "第 {0} / {1} 页 · 共 {2} 条", en: "Page {0}/{1} · {2} total", ru: "Стр. {0}/{1} · всего {2}" },
    "common.perPage":     { zh: "每页", en: "Per page", ru: "На стр." },
    "common.perPage20":   { zh: "20 条/页", en: "20 per page", ru: "20 на стр." },
    "common.perPage50":   { zh: "50 条/页", en: "50 per page", ru: "50 на стр." },
    "common.perPage100":  { zh: "100 条/页", en: "100 per page", ru: "100 на стр." },
    "common.enabled":     { zh: "已启用", en: "Enabled", ru: "Включено" },
    "common.disabled":    { zh: "未启用", en: "Disabled", ru: "Отключено" },

    /* ---- Title / Header ---- */
    "page.title":         { zh: "Anamnesis 控制台", en: "Anamnesis Console", ru: "Консоль Anamnesis" },
    "header.title":       { zh: "Anamnesis 管理面板", en: "Anamnesis Dashboard", ru: "Панель Anamnesis" },
    "header.subtitle":    { zh: "长期记忆与会话管理 · 基于混合检索的智能记忆系统", en: "Long-term memory & session management · Hybrid retrieval system", ru: "Долгосрочная память и управление сессиями · Гибридная поисковая система" },
    "header.theme":       { zh: "切换主题", en: "Toggle theme", ru: "Сменить тему" },
    "header.lang":        { zh: "语言", en: "Language", ru: "Язык" },
    "language.current.zh": { zh: "中文", en: "Chinese", ru: "Китайский" },
    "language.current.en": { zh: "英文", en: "English", ru: "Английский" },
    "language.current.ru": { zh: "俄文", en: "Russian", ru: "Русский" },
    "language.toast":     { zh: "语言：{0}", en: "Language: {0}", ru: "Язык: {0}" },

    /* ---- Navigation ---- */
    "nav.memory":         { zh: "记忆管理", en: "Memory", ru: "Память" },
    "nav.graph":          { zh: "知识图谱", en: "Knowledge Graph", ru: "Граф знаний" },
    "nav.recallTest":     { zh: "召回测试", en: "Recall Test", ru: "Тест поиска" },
    "nav.system":         { zh: "系统概览", en: "System", ru: "Система" },
    "nav.recall":         { zh: "召回测试", en: "Recall Test", ru: "Тест поиска" },
    "nav.prompts":        { zh: "提示词管理", en: "Prompts", ru: "Промпты" },
    "nav.profiles":       { zh: "用户档案", en: "User Profiles", ru: "Профили пользователей" },

    /* ---- User Profiles ---- */
    "profile.enabled":   { zh: "档案提取已启用", en: "Profile extraction enabled", ru: "Извлечение профилей включено" },
    "profile.disabled":  { zh: "档案提取未启用；已有条目仍可查看和删除", en: "Profile extraction disabled; existing facts remain visible and deletable", ru: "Извлечение отключено; существующие записи доступны для просмотра и удаления" },
    "profile.scopeMode.session": { zh: "默认按平台、用户和聊天来源隔离。AstrBot /new 只重置对话历史、不改变聊天来源时，档案会保留。此管理员页面可查看所有作用域。", en: "Separated by platform, user, and chat origin. If AstrBot /new resets history without changing the chat origin, the profile remains. This admin page shows all scopes.", ru: "Разделено по платформе, пользователю и источнику чата. Если /new сбрасывает историю без смены источника, профиль сохраняется. Эта страница администратора показывает все области." },
    "profile.scopeMode.user": { zh: "按平台和用户跨聊天共享；配置的隔离会话仍独立。此管理员页面可查看所有作用域。", en: "Shared across chats by platform and user; configured isolated sessions remain separate. This admin page shows all scopes.", ru: "Общий для чатов по платформе и пользователю; настроенные изолированные сессии остаются отдельными. Страница администратора показывает все области." },
    "profile.scopeMode.unknown": { zh: "当前档案隔离模式：{0}。此管理员页面可查看所有作用域。", en: "Profile scope mode: {0}. This admin page shows all scopes.", ru: "Режим области профиля: {0}. Эта страница администратора показывает все области." },
    "profile.refreshTitle": { zh: "刷新档案", en: "Refresh profiles", ru: "Обновить профили" },
    "profile.reset": { zh: "重置筛选", en: "Reset filters", ru: "Сбросить фильтры" },
    "profile.resetTitle": { zh: "重置档案筛选", en: "Reset profile filters", ru: "Сбросить фильтры профилей" },
    "profile.scopeTitle": { zh: "按档案作用域筛选", en: "Filter by profile scope", ru: "Фильтр по области профиля" },
    "profile.sessionTitle": { zh: "按来源会话筛选", en: "Filter by source session", ru: "Фильтр по исходной сессии" },
    "profile.allScopes": { zh: "全部作用域", en: "All scopes", ru: "Все области" },
    "profile.allSessions": { zh: "全部来源会话", en: "All source sessions", ru: "Все исходные сессии" },
    "profile.keyPh": { zh: "按档案键筛选…", en: "Filter by profile key…", ru: "Поиск по ключу профиля…" },
    "profile.key": { zh: "档案键", en: "Key", ru: "Ключ" },
    "profile.category": { zh: "类别", en: "Category", ru: "Категория" },
    "profile.value": { zh: "内容", en: "Value", ru: "Значение" },
    "profile.scope": { zh: "档案作用域", en: "Profile scope", ru: "Область профиля" },
    "profile.sourceSession": { zh: "来源会话", en: "Source session", ru: "Исходная сессия" },
    "profile.confidence": { zh: "置信度", en: "Confidence", ru: "Уверенность" },
    "profile.updated": { zh: "更新时间", en: "Updated", ru: "Обновлено" },
    "profile.expires": { zh: "过期时间", en: "Expires", ru: "Истекает" },
    "profile.never": { zh: "不过期", en: "Never", ru: "Без срока" },
    "profile.delete": { zh: "删除", en: "Delete", ru: "Удалить" },
    "profile.deleteTitle": { zh: "删除此档案条目", en: "Delete this profile fact", ru: "Удалить эту запись профиля" },
    "profile.deleteConfirmTitle": { zh: "确认删除档案条目？", en: "Delete profile fact?", ru: "Удалить запись профиля?" },
    "profile.deleteConfirmMessage": { zh: "将从作用域“{1}”中永久删除“{0}”。只删除这一项，无法撤销。", en: "Permanently delete “{0}” from scope “{1}”? Only this fact is affected. This cannot be undone.", ru: "Навсегда удалить «{0}» из области «{1}»? Затронута только эта запись. Отменить нельзя." },
    "profile.deleteSuccess": { zh: "已删除 {0} 项档案", en: "Deleted {0} profile fact(s)", ru: "Удалено записей профиля: {0}" },
    "profile.deleteFailed": { zh: "删除档案失败", en: "Failed to delete profile fact", ru: "Не удалось удалить запись профиля" },
    "profile.fetchFailed": { zh: "加载档案失败", en: "Failed to load profiles", ru: "Не удалось загрузить профили" },
    "profile.fact": { zh: "档案", en: "Profile", ru: "Профиль" },
    "profile.recentChat": { zh: "最近群聊 / 用户", en: "Recent group / user", ru: "Последняя группа / пользователь" },
    "profile.groupWithId": { zh: "群聊 {0}", en: "Group {0}", ru: "Группа {0}" },
    "profile.privateOrUnknown": { zh: "私聊或未记录群名", en: "Private chat or group name unavailable", ru: "Личный чат или имя группы недоступно" },
    "profile.groupFactCount": { zh: "{0} 条档案", en: "{0} facts", ru: "{0} фактов" },
    "profile.detailBadge": { zh: "用户档案", en: "User Profile", ru: "Профиль пользователя" },
    "profile.editTitle": { zh: "编辑用户档案", en: "Edit User Profile", ru: "Редактировать профиль" },
    "profile.editSection": { zh: "档案内容", en: "Profile fact", ru: "Факт профиля" },
    "profile.sourceDetails": { zh: "来源详情", en: "Source details", ru: "Сведения об источнике" },
    "profile.sourceUser": { zh: "最近用户昵称", en: "Recent user name", ru: "Последнее имя пользователя" },
    "profile.sourceMemory": { zh: "来源记忆 ID", en: "Source memory ID", ru: "ID исходной памяти" },
    "profile.expiresHint": { zh: "留空表示不过期。修改后会更新档案的更新时间。", en: "Leave blank for no expiry. Saving updates the profile timestamp.", ru: "Оставьте пустым, чтобы не истекал. Сохранение обновляет время профиля." },
    "profile.invalidFields": { zh: "请检查内容、类别和置信度", en: "Check the value, category, and confidence", ru: "Проверьте значение, категорию и уверенность" },
    "profile.invalidExpiry": { zh: "过期时间格式无效", en: "Invalid expiry time", ru: "Недопустимое время истечения" },
    "profile.updateSuccess": { zh: "档案已更新", en: "Profile updated", ru: "Профиль обновлён" },
    "profile.updateFailed": { zh: "更新档案失败", en: "Failed to update profile", ru: "Не удалось обновить профиль" },
    "profile.category.identity": { zh: "身份", en: "Identity", ru: "Идентичность" },
    "profile.category.preference": { zh: "偏好", en: "Preference", ru: "Предпочтение" },
    "profile.category.status": { zh: "状态", en: "Status", ru: "Статус" },
    "profile.category.task_preference": { zh: "任务偏好", en: "Task preference", ru: "Предпочтение задачи" },
    "profile.category.constraint": { zh: "约束", en: "Constraint", ru: "Ограничение" },

    /* ---- Nuke ---- */
    "nuke.cancel":        { zh: "取消核爆", en: "Cancel Nuke", ru: "Отменить сброс" },
    "nuke.button":        { zh: "核爆清除", en: "Nuke Clear", ru: "Полный сброс" },
    "nuke.startToast":    { zh: "核爆倒计时启动！", en: "Nuke countdown started!", ru: "Обратный отсчёт запущен!" },
    "nuke.cancelledToast":{ zh: " 核爆已取消！记忆保留", en: " Nuke cancelled! Memories preserved.", ru: " Сброс отменён! Память сохранена." },
    "nuke.cancelFail":    { zh: "取消失败，请稍后重试", en: "Cancel failed, please retry", ru: "Не удалось отменить, попробуйте позже" },
    "nuke.countdown":     { zh: "所有记忆将在 {0} 秒后被抹除。立即取消以中止核爆！", en: "All memories will be erased in {0}s. Cancel now to abort!", ru: "Вся память будет удалена через {0} сек. Отмените сейчас!" },
    "nuke.erasing":       { zh: "正在抹除所有记忆... 请保持窗口打开。", en: "Erasing all memories... Keep this window open.", ru: "Удаление всей памяти... Не закрывайте окно." },
    "nuke.doneTable":     { zh: " 核爆完成！所有记忆已被抹除。点击「刷新」重新加载。", en: " Nuke complete! All memories erased. Click Refresh to reload.", ru: " Сброс завершён! Вся память удалена. Нажмите Обновить." },
    "nuke.doneToast":     { zh: " 核爆完成！所有记忆已从界面移除（仅视觉效果）", en: " Nuke complete! All memories removed (visual only).", ru: " Сброс завершён! Память удалена (визуально)." },
    "nuke.cantStart":     { zh: "无法启动核爆模式", en: "Cannot start nuke mode", ru: "Не удалось запустить режим сброса" },

    /* ---- Stats ---- */
    "stats.total":        { zh: "总记忆", en: "Total", ru: "Всего" },
    "stats.active":       { zh: "活跃", en: "Active", ru: "Активно" },
    "stats.archived":     { zh: "已归档", en: "Archived", ru: "Архив" },
    "stats.deleted":      { zh: "已删除", en: "Deleted", ru: "Удалено" },
    "stats.sessions":     { zh: "活跃会话", en: "Active Sessions", ru: "Активных сессий" },
    "stats.graphNodes":   { zh: "图谱节点", en: "Graph Nodes", ru: "Узлы графа" },
    "stats.atoms":        { zh: "原子记忆", en: "Atoms", ru: "Атомы" },

    /* ---- Filter ---- */
    "filter.keyword":     { zh: "关键字（支持 memory_id / 内容搜索）", en: "Keyword (memory_id / content)", ru: "Ключевое слово (memory_id / контент)" },
    "filter.sessionId":   { zh: "会话 ID（可选）", en: "Session ID (optional)", ru: "ID сессии (опц.)" },
    "filter.groupsAll":   { zh: "全部会话", en: "All conversations", ru: "Все чаты" },
    "filter.groupsPick":  { zh: "按群筛选", en: "Filter by group", ru: "Фильтр по группе" },
    "filter.groupsSelected": { zh: "按群筛选（{0}）", en: "Filter by group ({0})", ru: "Фильтр по группе ({0})" },
    "filter.groupsQuery": { zh: "搜索群名、群号或平台", en: "Find by group name, ID or platform", ru: "Поиск по имени группы, ID или платформе" },
    "filter.groupsCount": { zh: "{0} 条记忆", en: "{0} memories", ru: "Записей: {0}" },
    "filter.groupsMore":  { zh: "加载更多群", en: "More groups", ru: "Ещё группы" },
    "filter.groupsEmpty": { zh: "没有找到匹配的群", en: "No matching groups", ru: "Подходящих групп нет" },
    "filter.groupsError": { zh: "无法加载群列表。请重新打开群筛选重试。", en: "Couldn't load groups. Open the group filter again to retry.", ru: "Не удалось загрузить группы. Откройте фильтр заново." },
    "filter.statusAll":   { zh: "全部状态", en: "All Statuses", ru: "Все статусы" },
    "filter.statusActive":{ zh: "活跃", en: "Active", ru: "Активно" },
    "filter.statusArchived":{ zh: "已归档", en: "Archived", ru: "Архив" },
    "filter.statusDeleted":{ zh: "已删除", en: "Deleted", ru: "Удалено" },
    "filter.typeAll":     { zh: "全部类型", en: "All Types", ru: "Все типы" },
    "filter.apply":       { zh: "筛选", en: "Filter", ru: "Фильтр" },

    /* ---- Sort ---- */
    "sort.createdDesc":   { zh: "最新创建", en: "Newest first", ru: "Сначала новые" },
    "sort.createdAsc":    { zh: "最早创建", en: "Oldest first", ru: "Сначала старые" },
    "sort.updatedDesc":   { zh: "最近更新", en: "Recently updated", ru: "Недавно обновлено" },
    "sort.importanceDesc":{ zh: "重要性高到低", en: "Importance high to low", ru: "Важность по убыванию" },
    "sort.importanceAsc": { zh: "重要性低到高", en: "Importance low to high", ru: "Важность по возрастанию" },
    "sort.typeAsc":       { zh: "类型 A-Z", en: "Type A-Z", ru: "Тип A-Z" },

    /* ---- Table ---- */
    "table.id":           { zh: "记忆 ID", en: "Memory ID", ru: "ID памяти" },
    "table.summary":      { zh: "摘要", en: "Summary", ru: "Сводка" },
    "table.type":         { zh: "类型", en: "Type", ru: "Тип" },
    "table.importance":   { zh: "重要性", en: "Importance", ru: "Важность" },
    "table.status":       { zh: "状态", en: "Status", ru: "Статус" },
    "table.created":      { zh: "创建时间", en: "Created", ru: "Создано" },
    "table.lastAccess":   { zh: "最后访问", en: "Last Access", ru: "Доступ" },
    "table.actions":      { zh: "操作", en: "Actions", ru: "Действия" },
    "table.detail":       { zh: "详情", en: "Detail", ru: "Детали" },
    "table.noSummary":    { zh: "（无摘要）", en: "(No summary)", ru: "(Нет сводки)" },
    "table.noContent":    { zh: "（无内容）", en: "(No content)", ru: "(Нет контента)" },
    "table.noData":       { zh: "暂无数据", en: "No data", ru: "Нет данных" },
    "table.na":           { zh: "--", en: "--", ru: "--" },
    "table.updated":      { zh: "更新于 {0}", en: "Updated {0}", ru: "Обновлено {0}" },
    "table.consolidated": { zh: "整合 {0}", en: "Merged {0}", ru: "Объединено {0}" },
    "table.consolidatedTitle":{ zh: "由记忆整合合并产生", en: "Produced by memory consolidation", ru: "Создано консолидацией памяти" },

    /* ---- Pagination ---- */
    "pagination.prev":    { zh: "上一页", en: "Previous", ru: "Пред." },
    "pagination.next":    { zh: "下一页", en: "Next", ru: "След." },
    "pagination.allLoaded":{ zh: "共 {0} 条记录（已加载全部）", en: "{0} records (all loaded)", ru: "{0} записей (загружено все)" },
    "pagination.filtering":{ zh: "筛选中:", en: "Filtering:", ru: "Фильтр:" },
    "pagination.byKeyword":{ zh: "关键词=\"{0}\"", en: "keyword=\"{0}\"", ru: "слово=\"{0}\"" },
    "pagination.byStatus":{ zh: "状态=\"{0}\"", en: "status=\"{0}\"", ru: "статус=\"{0}\"" },
    "pagination.bySession":{ zh: "会话=\"{0}\"", en: "session=\"{0}\"", ru: "сессия=\"{0}\"" },

    /* ---- Search / Results Toast ---- */
    "search.resultToast": { zh: "搜索结果：找到 {0} 条记忆，当前显示第 {1} 条", en: "Search: {0} memories found, showing {1}", ru: "Поиск: найдено {0}, показано {1}" },

    /* ---- Delete ---- */
    "delete.confirmTitle":{ zh: "确认删除？", en: "Confirm Delete?", ru: "Подтвердить удаление?" },
    "delete.selected":    { zh: "删除所选 ({0})", en: "Delete selected ({0})", ru: "Удалить выбранные ({0})" },
    "delete.selectedTitle":{ zh: "删除已勾选的记忆", en: "Delete selected memories", ru: "Удалить выбранные записи" },
    "delete.selectAll":   { zh: "选择当前页全部记忆", en: "Select all memories on this page", ru: "Выбрать все записи на этой странице" },
    "delete.selectOne":   { zh: "选择记忆 #{0}", en: "Select memory #{0}", ru: "Выбрать память #{0}" },
    "delete.error":       { zh: "删除失败，请稍后重试", en: "Delete failed, please try again later", ru: "Ошибка удаления, попробуйте позже" },
    "delete.clearSelection": { zh: "清除勾选", en: "Clear selection", ru: "Снять выбор" },
    "delete.selectionLimit": { zh: "每次最多勾选 {0} 条记忆", en: "Select up to {0} memories at a time", ru: "За раз можно выбрать до {0} записей" },
    "delete.progress":    { zh: "删除进度", en: "Deletion progress", ru: "Ход удаления" },
    "delete.history":     { zh: "操作记录", en: "Operation history", ru: "История операций" },
    "delete.undo":        { zh: "撤销删除", en: "Undo deletion", ru: "Отменить удаление" },
    "delete.retryStatus": { zh: "重查进度", en: "Check status", ru: "Проверить статус" },
    "delete.failedIds":   { zh: "失败的记忆 ID", en: "Failed memory IDs", ru: "ID записей с ошибкой" },
    "delete.permanentAction": { zh: "永久删除", en: "Delete permanently", ru: "Удалить безвозвратно" },
    "delete.permanentConfirm": { zh: "将永久删除 {0} 条记忆。", en: "Permanently delete {0} memories?", ru: "Безвозвратно удалить {0} записей?" },
    "delete.recoveryConfirm": { zh: "将 {0} 条记忆归档并保留恢复记录。你可以在操作记录的保留期内撤销。", en: "Archive {0} memories with a recovery record. You can undo while the record is retained.", ru: "Архивировать {0} записей. Их можно восстановить, пока хранится журнал операции." },
    "delete.recoveryAction": { zh: "删除并保留恢复记录", en: "Delete with recovery", ru: "Удалить с восстановлением" },
    "delete.submitting":  { zh: "正在提交删除任务…", en: "Submitting deletion…", ru: "Запуск удаления…" },
    "delete.restoring":   { zh: "正在恢复记忆…", en: "Restoring memories…", ru: "Восстановление записей…" },
    "delete.jobBusy":     { zh: "已有删除操作正在跟踪，请在进度栏查看。", en: "A deletion is already tracked in the progress bar.", ru: "Ход текущего удаления показан в строке состояния." },
    "delete.submitFailed": { zh: "未收到删除任务回执。请先查看操作记录。{0}", en: "No deletion receipt received. Check operation history first. {0}", ru: "Нет подтверждения удаления. Проверьте историю операций. {0}" },
    "delete.statusError": { zh: "删除进度回执无效", en: "Invalid deletion status response", ru: "Некорректный ответ о ходе удаления" },
    "delete.statusFailed": { zh: "暂时无法读取删除进度。{0}", en: "Deletion progress is unavailable. {0}", ru: "Ход удаления недоступен. {0}" },
    "delete.restoreError": { zh: "恢复记忆失败", en: "Memory restore failed", ru: "Ошибка восстановления" },
    "delete.restoreFailed": { zh: "恢复失败。{0}", en: "Restore failed. {0}", ru: "Ошибка восстановления. {0}" },
    "delete.restoreSummary": { zh: "已恢复 {0} 条记忆 · 冲突 {1} 条", en: "Restored {0} · {1} conflicts", ru: "Восстановлено {0} · Конфликтов {1}" },
    "delete.wasRestored": { zh: "本次删除已撤销", en: "Deletion was undone", ru: "Удаление отменено" },
    "delete.wasPurged":   { zh: "本次删除已永久清除", en: "Memories were permanently removed", ru: "Записи удалены безвозвратно" },
    "delete.recoveryCount": { zh: "已归档 {0} · 失败 {1}", en: "{0} archived · {1} failed", ru: "Архивировано {0} · Ошибок {1}" },
    "delete.permanentCount": { zh: "已删除 {0} · 失败 {1}", en: "{0} deleted · {1} failed", ru: "Удалено {0} · Ошибок {1}" },
    "delete.job.queued": { zh: "删除任务排队中 · 共 {1} 条", en: "Deletion queued · {1} total", ru: "Удаление в очереди · Всего {1}" },
    "delete.job.running": { zh: "正在删除 {0}/{1} · {2}", en: "Deleting {0}/{1} · {2}", ru: "Удаление {0}/{1} · {2}" },
    "delete.job.completed": { zh: "删除完成 · {2}", en: "Deletion complete · {2}", ru: "Удаление завершено · {2}" },
    "delete.job.partial": { zh: "已处理 {0}/{1} · {2}", en: "Processed {0}/{1} · {2}", ru: "Обработано {0}/{1} · {2}" },
    "delete.job.failed": { zh: "删除失败 · 已处理 {0}/{1} · {2}", en: "Deletion failed · {0}/{1} processed · {2}", ru: "Ошибка удаления · Обработано {0}/{1} · {2}" },
    "delete.job.interrupted": { zh: "删除已中断 · 已处理 {0}/{1} · {2}", en: "Deletion interrupted · {0}/{1} processed · {2}", ru: "Удаление прервано · Обработано {0}/{1} · {2}" },

    "batchEdit.button":   { zh: "批量编辑 ({0})", en: "Batch edit ({0})", ru: "Массовое редактирование ({0})" },
    "batchEdit.title":    { zh: "批量编辑 {0} 条记忆", en: "Batch edit {0} memories", ru: "Массовое редактирование {0} записей" },
    "batchEdit.field":    { zh: "编辑字段", en: "Field to edit", ru: "Поле для изменения" },
    "batchEdit.importance":{ zh: "重要性", en: "Importance", ru: "Важность" },
    "batchEdit.status":   { zh: "状态", en: "Status", ru: "Статус" },
    "batchEdit.type":     { zh: "类型", en: "Type", ru: "Тип" },
    "batchEdit.value":    { zh: "新值", en: "New value", ru: "Новое значение" },
    "batchEdit.typePlaceholder":{ zh: "如 FACT / EVENT / PREFERENCE", en: "e.g. FACT / EVENT / PREFERENCE", ru: "напр. FACT / EVENT / PREFERENCE" },
    "batchEdit.apply":    { zh: "应用", en: "Apply", ru: "Применить" },
    "batchEdit.success":  { zh: "已成功更新 {0} 条记忆", en: "Successfully updated {0} memories", ru: "Обновлено {0} записей" },
    "batchEdit.partialFailed":{ zh: "部分更新失败：成功 {0} 条，失败 {1} 条", en: "Partial failure: {0} succeeded, {1} failed", ru: "Частичная ошибка: {0} обновлено, {1} не обновлено" },
    "batchEdit.error":    { zh: "批量编辑失败，请稍后重试", en: "Batch edit failed, please try again later", ru: "Ошибка массового редактирования, попробуйте позже" },
    "batchEdit.valueRequired":{ zh: "请输入新值", en: "Please enter a new value", ru: "Введите новое значение" },
    "batchEdit.importanceRange":{ zh: "重要性必须在 0-10 之间", en: "Importance must be between 0 and 10", ru: "Важность должна быть от 0 до 10" },

    /* ---- Import / Export ---- */
    "transfer.formatTitle":{ zh: "导出文件格式", en: "Export file format", ru: "Формат экспорта" },
    "transfer.duplicateTitle":{ zh: "导入重复项处理方式", en: "Duplicate handling during import", ru: "Обработка дубликатов при импорте" },
    "transfer.skipDuplicates":{ zh: "跳过重复", en: "Skip duplicates", ru: "Пропускать дубликаты" },
    "transfer.allowDuplicates":{ zh: "允许重复", en: "Allow duplicates", ru: "Разрешить дубликаты" },
    "transfer.export":    { zh: "导出", en: "Export", ru: "Экспорт" },
    "transfer.import":    { zh: "导入", en: "Import", ru: "Импорт" },
    "transfer.exportSelected": { zh: "导出所选（{0}）", en: "Export selected ({0})", ru: "Экспорт выбранных ({0})" },
    "transfer.exportGroup": { zh: "导出该群全部记忆", en: "Export entire group", ru: "Экспорт всей группы" },
    "transfer.exportGroupTitle": { zh: "导出此群的所有类型和状态，包含当前筛选范围外的记忆", en: "Export all memory types and statuses in this group, including those outside the current filters", ru: "Экспорт всех типов и статусов этой группы, включая записи за пределами текущих фильтров" },
    "transfer.exportAll": { zh: "导出全部记忆", en: "Export all memories", ru: "Экспорт всех записей" },
    "transfer.importTitle":{ zh: "导入 JSON 或 CSV 记忆文件", en: "Import a JSON or CSV memory file", ru: "Импорт файла памяти JSON или CSV" },
    "transfer.exportSuccess":{ zh: "已导出 {0} 条记忆", en: "Exported {0} memories", ru: "Экспортировано записей: {0}" },
    "transfer.importPreviewTitle":{ zh: "确认导入记忆", en: "Confirm Memory Import", ru: "Подтвердить импорт памяти" },
    "transfer.importPreview":{ zh: "有效 {0} 条，计划导入 {1} 条，重复 {2} 条，无效 {3} 条，需要 LLM 总结 {4} 条。", en: "Valid: {0}; planned: {1}; duplicates: {2}; invalid: {3}; requiring LLM summaries: {4}.", ru: "Корректно: {0}; к импорту: {1}; дубликаты: {2}; ошибки: {3}; требуют LLM: {4}." },
    "transfer.importSuccess":{ zh: "已导入 {0} 条，跳过重复 {1} 条，失败 {2} 条", en: "Imported {0}; skipped {1} duplicates; failed {2}", ru: "Импортировано: {0}; пропущено дубликатов: {1}; ошибок: {2}" },
    "transfer.fileTooLarge":{ zh: "导入文件不能超过 50 MiB", en: "Import file must not exceed 50 MiB", ru: "Файл импорта не должен превышать 50 MiB" },
    "transfer.failed":    { zh: "记忆导入或导出失败", en: "Memory import or export failed", ru: "Ошибка импорта или экспорта памяти" },

    /* ---- Archive ---- */
    "archive.success":    { zh: "已归档 {0} 条记忆", en: "Archived {0} memories", ru: "Архивировано {0} записей" },
    "archive.fail":       { zh: "归档失败", en: "Archive failed", ru: "Ошибка архивации" },
    "archive.error":      { zh: "归档失败", en: "Archive failed", ru: "Ошибка архивации" },

    /* ---- Detail Drawer ---- */
    "detail.title":       { zh: "记忆详情", en: "Memory Detail", ru: "Детали памяти" },
    "detail.edit":        { zh: "编辑记忆", en: "Edit Memory", ru: "Редактировать" },
    "detail.close":       { zh: "关闭详情", en: "Close detail", ru: "Закрыть" },
    "detail.memoryId":    { zh: "记忆 ID", en: "Memory ID", ru: "ID памяти" },
    "detail.source":      { zh: "来源", en: "Source", ru: "Источник" },
    "detail.sourceCustom":{ zh: "自定义存储", en: "Custom Storage", ru: "Пользовательское" },
    "detail.sourceVector":{ zh: "向量存储", en: "Vector Storage", ru: "Векторное" },
    "detail.status":      { zh: "状态", en: "Status", ru: "Статус" },
    "detail.importance":  { zh: "重要性", en: "Importance", ru: "Важность" },
    "detail.type":        { zh: "类型", en: "Type", ru: "Тип" },
    "detail.created":     { zh: "创建时间", en: "Created", ru: "Создано" },
    "detail.lastAccess":  { zh: "最后访问", en: "Last Access", ru: "Доступ" },
    "detail.notFound":    { zh: "未找到对应的记录", en: "Record not found", ru: "Запись не найдена" },

    /* ---- Edit Modal ---- */
    "edit.title":         { zh: "编辑记忆", en: "Edit Memory", ru: "Редактировать память" },
    "edit.field":         { zh: "编辑字段", en: "Edit Field", ru: "Поле" },
    "edit.fieldContent":  { zh: "内容", en: "Content", ru: "Содержимое" },
    "edit.fieldImportance":{ zh: "重要性", en: "Importance", ru: "Важность" },
    "edit.fieldType":     { zh: "类型", en: "Type", ru: "Тип" },
    "edit.fieldStatus":   { zh: "状态", en: "Status", ru: "Статус" },
    "edit.newContent":    { zh: "新内容", en: "New Content", ru: "Новое содержимое" },
    "edit.newContentPh":  { zh: "输入新的记忆内容", en: "Enter new memory content", ru: "Введите новое содержимое" },
    "edit.newImportance": { zh: "新重要性 (0-10)", en: "New Importance (0-10)", ru: "Новая важность (0-10)" },
    "edit.importanceHint":{ zh: "重要性越高，记忆被召回的优先级越高", en: "Higher importance → higher recall priority", ru: "Выше важность → выше приоритет" },
    "edit.newType":       { zh: "新类型", en: "New Type", ru: "Новый тип" },
    "edit.typePh":        { zh: "如: FACT, EVENT, PREFERENCE", en: "e.g. FACT, EVENT, PREFERENCE", ru: "напр. FACT, EVENT, PREFERENCE" },
    "edit.typeHint":      { zh: "记忆类型用于分类管理", en: "Memory type is used for categorization", ru: "Тип памяти для категоризации" },
    "edit.newStatus":     { zh: "新状态", en: "New Status", ru: "Новый статус" },
    "edit.statusPh":      { zh: "活跃", en: "Active", ru: "Активно" },
    "edit.statusArchived":{ zh: "已归档", en: "Archived", ru: "Архив" },
    "edit.statusDeleted": { zh: "已删除", en: "Deleted", ru: "Удалено" },
    "edit.statusHint":    { zh: "已删除的记忆不会被召回", en: "Deleted memories won't be recalled", ru: "Удалённая память не извлекается" },
    "edit.reason":        { zh: "更新原因 (可选)", en: "Update Reason (optional)", ru: "Причина (опц.)" },
    "edit.reasonPh":      { zh: "说明本次更新的原因", en: "Explain the reason for this update", ru: "Укажите причину обновления" },
    "edit.noItem":        { zh: "未找到当前记忆信息", en: "Current memory info not found", ru: "Информация о памяти не найдена" },
    "edit.enterValue":    { zh: "请输入新值", en: "Please enter a new value", ru: "Введите новое значение" },
    "edit.updateFailed":  { zh: "更新失败", en: "Update failed", ru: "Ошибка обновления" },
    "edit.success":       { zh: "更新成功", en: "Update successful", ru: "Обновлено успешно" },

    /* ---- Status pills ---- */
    "status.active":      { zh: "活跃", en: "Active", ru: "Активно" },
    "status.archived":    { zh: "已归档", en: "Archived", ru: "Архив" },
    "status.deleted":     { zh: "已删除", en: "Deleted", ru: "Удалено" },

    /* ---- Type labels ---- */
    "type.general":       { zh: "通用", en: "General", ru: "Общее" },
    "type.fact":          { zh: "事实", en: "Fact", ru: "Факт" },
    "type.factual":       { zh: "事实", en: "Factual", ru: "Факт" },
    "type.preference":    { zh: "偏好", en: "Preference", ru: "Предпочтение" },
    "type.event":         { zh: "事件", en: "Event", ru: "Событие" },
    "type.episodic":      { zh: "事件", en: "Episodic", ru: "Эпизод" },
    "type.relational":    { zh: "关系", en: "Relational", ru: "Связь" },
    "type.planned":       { zh: "计划", en: "Planned", ru: "План" },
    "type.opinion":       { zh: "观点", en: "Opinion", ru: "Мнение" },

    /* ---- Graph Hero ---- */
    "graph.kicker":       { zh: "Graph Memory Explorer", en: "Graph Memory Explorer", ru: "Graph Memory Explorer" },
    "graph.title":        { zh: "知识图谱视图", en: "Knowledge Graph View", ru: "Граф знаний" },
    "graph.subtitle":     { zh: "从双路四模式召回结果中观察人物、主题、事实与记忆之间的连接。", en: "Explore connections between people, topics, facts, and memories from dual-route four-mode recall.", ru: "Исследуйте связи между людьми, темами, фактами и памятью из двухмаршрутного четырёхрежимного поиска." },

    /* ---- Graph Toolbar ---- */
    "graph.queryLabel":   { zh: "图谱查询", en: "Graph Query", ru: "Запрос графа" },
    "graph.queryPh":      { zh: "输入人物、主题、事实或整句，查看召回到的图谱子图", en: "Enter a person, topic, fact or sentence to view the recalled subgraph", ru: "Введите персону, тему, факт или фразу для просмотра подграфа" },
    "graph.sessionLabel": { zh: "会话过滤", en: "Session Filter", ru: "Фильтр сессии" },
    "graph.sessionPh":    { zh: "可选：限定 session_id", en: "Optional: limit to session_id", ru: "Опц.: ограничить session_id" },
    "graph.personaLabel": { zh: "人格过滤", en: "Persona Filter", ru: "Фильтр персоны" },
    "graph.personaPh":    { zh: "可选：限定 persona_id", en: "Optional: limit to persona_id", ru: "Опц.: ограничить persona_id" },
    "graph.memoryIdLabel":{ zh: "记忆 ID", en: "Memory ID", ru: "ID памяти" },
    "graph.memoryIdPh":   { zh: "输入记忆 ID 定位局部子图", en: "Enter memory ID to locate subgraph", ru: "Введите ID памяти для поиска подграфа" },
    "graph.searchBtn":    { zh: "检索图谱", en: "Search Graph", ru: "Искать в графе" },
    "graph.focusBtn":     { zh: "定位记忆", en: "Focus Memory", ru: "Фокус памяти" },
    "graph.overviewBtn":  { zh: "全量图谱", en: "Full Graph", ru: "Весь граф" },
    "graph.limitedBtn":   { zh: "受限概览", en: "Limited View", ru: "Ограниченный обзор" },

    /* ---- Graph Stats ---- */
    "graph.visibleNodes": { zh: "可视节点", en: "Visible Nodes", ru: "Видимых узлов" },
    "graph.nodes":        { zh: "节点", en: "Nodes", ru: "Узлы" },
    "graph.edges":        { zh: "关系", en: "Relations", ru: "Связи" },
    "graph.visibleEdges": { zh: "关系边", en: "Relation Edges", ru: "Связей" },
    "graph.visibleEntries":{ zh: "图谱条目", en: "Graph Entries", ru: "Записей графа" },
    "graph.routeLabel":   { zh: "检索视角", en: "Retrieval Route", ru: "Маршрут поиска" },
    "graph.visibleMemories":{ zh: "关联记忆", en: "Related Memories", ru: "Связанных памятей" },

    /* ---- Graph Panels ---- */
    "graph.canvasTitle":  { zh: "图谱画布", en: "Graph Canvas", ru: "Холст графа" },
    "graph.canvasSubtitle":{ zh: "点击节点、记忆卡片或召回结果即可切换焦点。", en: "Click nodes, memory cards or retrieval results to switch focus.", ru: "Нажмите узел, карточку памяти или результат поиска для смены фокуса." },
    "graph.focusDetail":  { zh: "焦点详情", en: "Focus Detail", ru: "Детали фокуса" },
    "graph.topNodes":     { zh: "核心节点", en: "Top Nodes", ru: "Ключевые узлы" },
    "graph.relatedMemories":{ zh: "相关记忆", en: "Related Memories", ru: "Связанная память" },
    "graph.retrievalPath":{ zh: "召回路径", en: "Retrieval Path", ru: "Путь поиска" },

    /* ---- Graph Status / Modes ---- */
    "graph.modeOverview": { zh: "最近概览", en: "Recent Overview", ru: "Обзор" },
    "graph.modeQuery":    { zh: "检索视图", en: "Retrieval View", ru: "Вид поиска" },
    "graph.modeFocus":    { zh: "记忆聚焦", en: "Memory Focus", ru: "Фокус памяти" },
    "graph.modeUnknown":  { zh: "图谱视图", en: "Graph View", ru: "Вид графа" },
    "graph.routeDual":    { zh: "文档 + 图 · 关键词 + 向量", en: "Doc + Graph · Keyword + Vector", ru: "Док + Граф · Ключ + Вектор" },
    "graph.routeBrowse":  { zh: "图谱浏览", en: "Graph Browse", ru: "Обзор графа" },
    "graph.statusDefault":{ zh: "展示图记忆中的核心连接。", en: "Showing core connections in graph memory.", ru: "Показаны основные связи в графе памяти." },
    "graph.statusQuery":  { zh: "当前展示 \"{0}\" 的双路四模式召回对应子图。", en: "Showing dual-route four-mode subgraph for \"{0}\".", ru: "Показан подграф для \"{0}\" (два маршрута, четыре режима)." },
    "graph.statusFocus":  { zh: "当前聚焦记忆 #{0} 的关系子图。", en: "Focused on relation subgraph of memory #{0}.", ru: "Фокус на подграфе связей памяти #{0}." },
    "graph.filterSession":{ zh: "会话 {0}", en: "Session {0}", ru: "Сессия {0}" },
    "graph.filterPersona":{ zh: "人格 {0}", en: "Persona {0}", ru: "Персона {0}" },
    "graph.filterPrefix": { zh: " 过滤条件：{0}", en: " Filter: {0}", ru: " Фильтр: {0}" },

    /* ---- Graph Node Types ---- */
    "graph.nodeTopic":    { zh: "主题", en: "Topic", ru: "Тема" },
    "graph.nodePerson":   { zh: "人物", en: "Person", ru: "Человек" },
    "graph.nodeFact":     { zh: "事实", en: "Fact", ru: "Факт" },
    "graph.nodeSummary":  { zh: "摘要", en: "Summary", ru: "Сводка" },
    "graph.nodeUnknown":  { zh: "节点", en: "Node", ru: "Узел" },

    /* ---- Graph Score Labels ---- */
    "graph.scoreDocKW":   { zh: "文档关键词", en: "Doc Keyword", ru: "Ключ. слова док." },
    "graph.scoreDocVec":  { zh: "文档向量", en: "Doc Vector", ru: "Вектор док." },
    "graph.scoreGraphKW": { zh: "图关键词", en: "Graph Keyword", ru: "Ключ. слова графа" },
    "graph.scoreGraphVec":{ zh: "图向量", en: "Graph Vector", ru: "Вектор графа" },

    /* ---- Graph Disabled ---- */
    "graph.disabledBadge":{ zh: "图记忆未启用", en: "Graph Disabled", ru: "Граф отключён" },
    "graph.disabledMsg":  { zh: "当前实例未启用图记忆功能，请先开启图记忆并完成索引。", en: "Graph memory is not enabled. Enable it and complete indexing first.", ru: "Граф памяти не включён. Включите его и завершите индексацию." },
    "graph.disabledRoute":{ zh: "未启用", en: "Disabled", ru: "Отключено" },
    "graph.disabledLegend":{ zh: "暂无图数据", en: "No graph data", ru: "Нет данных графа" },
    "graph.disabledMemories":{ zh: "暂无可展示的图记忆", en: "No graph memories to display", ru: "Нет граф-памятей для показа" },
    "graph.disabledRetrieval":{ zh: "点击\"全量图谱\"加载全部关系，或直接输入检索词。", en: "Click Full Graph to load every relation, or enter a search term.", ru: "Нажмите Весь граф для загрузки всех связей или введите запрос." },
    "graph.disabledInspector":{ zh: "请选择节点或记忆查看详细信息。", en: "Select a node or memory to view details.", ru: "Выберите узел или память для просмотра." },
    "graph.disabledCanvas":{ zh: "当前实例尚未启用图记忆。", en: "Graph memory is not yet enabled.", ru: "Граф памяти ещё не включён." },

    /* ---- Graph Error ---- */
    "graph.errorBadge":   { zh: "图谱加载失败", en: "Graph Load Failed", ru: "Ошибка загрузки графа" },
    "graph.errorLegend":  { zh: "请求失败", en: "Request Failed", ru: "Ошибка запроса" },
    "graph.errorFetch":   { zh: "无法加载图谱概览", en: "Cannot load graph overview", ru: "Не удалось загрузить обзор графа" },

    /* ---- Graph Canvas Messages ---- */
    "graph.canvasDefault":{ zh: "默认展示最近记忆的受限图谱概览。点击\"全量图谱\"查看全部关系，或直接输入检索词。", en: "Showing a constrained overview of recent memories by default. Click \"Full Graph\" for every relation, or enter a search term.", ru: "По умолчанию показан ограниченный обзор графа по последним воспоминаниям. Нажмите «Весь граф» для всех связей или введите запрос." },
    "graph.canvasNo3D":   { zh: "3D 图谱组件未加载，请刷新页面并检查静态资源。", en: "3D graph component not loaded. Refresh and check static assets.", ru: "3D компонент графа не загружен. Обновите страницу." },
    "graph.canvasEmpty":  { zh: "当前范围内暂无可视化图数据。", en: "No visible graph data in the current range.", ru: "Нет видимых данных графа в текущем диапазоне." },
    "graph.canvasNoScene":{ zh: "当前页面未能加载 3D 图谱组件，请刷新页面后重试。", en: "Failed to load 3D graph component. Refresh and retry.", ru: "Не удалось загрузить 3D компонент. Обновите страницу." },

    /* ---- Graph Loading ---- */
    "graph.loadingOverview":{ zh: "正在加载图谱概览...", en: "Loading graph overview...", ru: "Загрузка обзора графа..." },
    "graph.layouting":    { zh: "正在生成图谱布局...", en: "Preparing graph layout...", ru: "Подготовка макета графа..." },
    "graph.loadingQuery": { zh: "正在检索\"{0}\"相关图谱...", en: "Retrieving graph for \"{0}\"...", ru: "Поиск графа для \"{0}\"..." },
    "graph.loadingFocus": { zh: "正在聚焦记忆 #{0} 的关系图...", en: "Focusing on relation graph of memory #{0}...", ru: "Фокус на графе связей памяти #{0}..." },
    "graph.loadingGeneric":{ zh: "图谱载入中...", en: "Loading graph...", ru: "Загрузка графа..." },

    /* ---- Graph Errors (actions) ---- */
    "graph.queryFail":    { zh: "图谱检索失败", en: "Graph retrieval failed", ru: "Ошибка поиска в графе" },
    "graph.focusEmpty":   { zh: "请输入要定位的记忆 ID。", en: "Please enter a memory ID to focus.", ru: "Введите ID памяти для фокуса." },
    "graph.focusNotInt":  { zh: "记忆 ID 必须是整数。", en: "Memory ID must be an integer.", ru: "ID памяти должен быть целым числом." },
    "graph.focusFail":    { zh: "定位记忆失败", en: "Memory focus failed", ru: "Ошибка фокуса памяти" },
    "graph.statsFailed":  { zh: "获取图谱统计失败", en: "Failed to fetch graph stats", ru: "Не удалось получить статистику графа" },

    /* ---- Graph Legend ---- */
    "graph.legendEmpty":  { zh: "暂无图谱连接", en: "No graph connections", ru: "Нет соединений в графе" },

    /* ---- Graph Panels Content ---- */
    "graph.noTopNodes":   { zh: "暂无核心节点", en: "No top nodes", ru: "Нет ключевых узлов" },
    "graph.noRelatedMemories":{ zh: "暂无关联记忆", en: "No related memories", ru: "Нет связанной памяти" },
    "graph.noRetrieval":  { zh: "执行检索后，这里会展示文档 / 图 × 关键词 / 向量的召回细节。", en: "After retrieval, doc/graph × keyword/vector recall details appear here.", ru: "После поиска здесь появятся детали поиска док/граф × ключ/вектор." },
    "graph.noInspector":  { zh: "点击节点、记忆卡片或召回结果查看详细信息。", en: "Click a node, memory card or retrieval result to view details.", ru: "Нажмите узел, карточку памяти или результат поиска для деталей." },
    "graph.unnamedNode":  { zh: "未命名节点", en: "Unnamed Node", ru: "Безымянный узел" },
    "graph.noSummary":    { zh: "无摘要", en: "No summary", ru: "Нет сводки" },
    "graph.focusThisMemory":{ zh: "聚焦此记忆", en: "Focus This Memory", ru: "Фокус на память" },
    "graph.noSession":    { zh: "未设置会话", en: "No session set", ru: "Сессия не задана" },

    /* ---- Graph Inspector ---- */
    "graph.inspectorMemoryCount":{ zh: "关联记忆", en: "Related", ru: "Связано" },
    "graph.inspectorDegree":{ zh: "连接度", en: "Degree", ru: "Степень" },
    "graph.inspectorEntryCount":{ zh: "命中条目", en: "Hit Entries", ru: "Записей" },
    "graph.inspectorWeight":{ zh: "权重", en: "Weight", ru: "Вес" },
    "graph.inspectorRelatedMemories":{ zh: "相关记忆", en: "Related Memories", ru: "Связанная память" },
    "graph.inspectorNoRelatedMemories":{ zh: "暂无相关记忆", en: "No related memories", ru: "Нет связанной памяти" },
    "graph.inspectorRelatedEntries":{ zh: "相关条目", en: "Related Entries", ru: "Связанные записи" },
    "graph.inspectorNoRelatedEntries":{ zh: "暂无相关条目", en: "No related entries", ru: "Нет связанных записей" },
    "graph.inspectorNodeDist":{ zh: "节点分布", en: "Node Distribution", ru: "Распределение узлов" },
    "graph.inspectorNoNodes":{ zh: "暂无节点", en: "No nodes", ru: "Нет узлов" },
    "graph.inspectorGraphEntries":{ zh: "图谱条目", en: "Graph Entries", ru: "Записи графа" },
    "graph.inspectorNoGraphEntries":{ zh: "暂无图谱条目", en: "No graph entries", ru: "Нет записей графа" },
    "graph.inspectorNodeCount":{ zh: "节点", en: "Nodes", ru: "Узлы" },
    "graph.inspectorEntryCount2":{ zh: "条目", en: "Entries", ru: "Записи" },
    "graph.inspectorRelationCount":{ zh: "关系", en: "Relations", ru: "Связи" },
    "graph.inspectorImportance":{ zh: "重要性", en: "Importance", ru: "Важность" },
    "graph.inspectorMemory":{ zh: "记忆", en: "Memory", ru: "Память" },

    /* ---- Graph Tooltip ---- */
    "graph.tooltipMemory": { zh: "记忆 {0} · 关系 {1} · 条目 {2}", en: "Memory {0} · Rel {1} · Entries {2}", ru: "Память {0} · Связ {1} · Запис {2}" },

    /* ---- Graph Bridge Error ---- */
    "graph.bridgeError":  { zh: "当前页面必须运行在 AstrBot 官方插件 Page 内。", en: "This page must run inside an AstrBot plugin page.", ru: "Страница должна работать внутри страницы плагина AstrBot." },

    /* ---- Recall Test ---- */
    "recall.clearBtn":    { zh: "清空结果", en: "Clear Results", ru: "Очистить" },
    "recall.title":       { zh: "记忆召回功能测试", en: "Memory Recall Test", ru: "Тест поиска памяти" },
    "recall.subtitle":    { zh: "输入查询语句，测试混合检索引擎的召回能力", en: "Enter a query to test the hybrid retrieval engine", ru: "Введите запрос для теста гибридного поиска" },
    "recall.queryLabel":  { zh: "查询内容", en: "Query", ru: "Запрос" },
    "recall.queryPh":     { zh: "输入你的查询语句，系统将使用混合检索（BM25+向量相似度）进行召回", en: "Enter your query. The system uses hybrid retrieval (BM25 + vector similarity).", ru: "Введите запрос. Система использует гибридный поиск (BM25 + векторы)." },
    "recall.countLabel":  { zh: "返回数量", en: "Result Count", ru: "Кол-во результатов" },
    "recall.kLabel":      { zh: "结果数 (k)", en: "Results (k)", ru: "Результаты (k)" },
    "recall.countPh":     { zh: "返回的记忆数量", en: "Number of memories to return", ru: "Количество возвращаемых памятей" },
    "recall.sessionLabel":{ zh: "会话 ID (可选)", en: "Session ID (optional)", ru: "ID сессии (опц.)" },
    "recall.sessionPh":   { zh: "输入会话 ID 以过滤特定会话的记忆（支持多种格式）", en: "Enter session ID to filter memories (supports multiple formats)", ru: "Введите ID сессии для фильтрации (разные форматы)" },
    "recall.searchBtn":   { zh: "执行召回", en: "Run Recall", ru: "Запустить поиск" },
    "recall.resultTitle": { zh: "召回结果", en: "Recall Results", ru: "Результаты поиска" },
    "recall.resultCount": { zh: "召回数量", en: "Recall Count", ru: "Найдено" },
    "recall.resultsCount":{ zh: "{0} 条结果", en: "{0} results", ru: "{0} результатов" },
    "recall.time":        { zh: "查询耗时", en: "Query Time", ru: "Время запроса" },
    "recall.empty":       { zh: "暂无召回结果 · 请输入查询内容并执行召回", en: "No results · Enter a query and run recall", ru: "Нет результатов · Введите запрос и запустите поиск" },
    "recall.noMatch":     { zh: "未找到匹配的记忆", en: "No matching memories found", ru: "Совпадений не найдено" },
    "recall.noResults":   { zh: "未找到匹配的记忆", en: "No matching memories found", ru: "Совпадений не найдено" },
    "recall.enterQuery":  { zh: "请输入查询内容", en: "Please enter a query", ru: "Введите запрос" },
    "recall.queryRequired":{ zh: "请输入查询内容", en: "Please enter a query", ru: "Введите запрос" },
    "recall.searching":   { zh: "执行中...", en: "Running...", ru: "Поиск..." },
    "recall.successToast":{ zh: "成功召回 {0} 条记忆", en: "Recalled {0} memories", ru: "Найдено {0} памятей" },
    "recall.fail":        { zh: "召回失败", en: "Recall failed", ru: "Ошибка поиска" },
    "recall.testFailed":  { zh: "召回测试失败", en: "Recall test failed", ru: "Ошибка теста поиска" },
    "recall.timeElapsed": { zh: "耗时 {0} 秒", en: "{0}s elapsed", ru: "Затрачено {0} с" },

    /* ---- Recall Results Metadata ---- */
    "recall.resultId":    { zh: "记忆 ID:", en: "Memory ID:", ru: "ID памяти:" },
    "recall.resultScore": { zh: "相似度得分:", en: "Similarity Score:", ru: "Оценка схожести:" },
    "recall.resultSession":{ zh: "会话 UUID:", en: "Session UUID:", ru: "UUID сессии:" },
    "recall.resultImportance":{ zh: "重要性:", en: "Importance:", ru: "Важность:" },
    "recall.resultType":  { zh: "类型:", en: "Type:", ru: "Тип:" },
    "recall.resultStatus":{ zh: "状态:", en: "Status:", ru: "Статус:" },

    /* ---- Theme ---- */
    "theme.darkToast":    { zh: "已切换到深色模式", en: "Dark mode enabled", ru: "Тёмная тема включена" },
    "theme.lightToast":   { zh: "已切换到浅色模式", en: "Light mode enabled", ru: "Светлая тема включена" },

    /* ---- Bridge Error ---- */
    "bridge.error":       { zh: "未找到 AstrBot 接口，请从 AstrBot 插件页面打开", en: "AstrBot interface is missing. Open this page from AstrBot Plugins.", ru: "Интерфейс AstrBot не найден. Откройте страницу из списка плагинов AstrBot." },
    "bridge.timeout":     { zh: "连接 AstrBot 超时，请重新连接或刷新插件页面", en: "AstrBot connection timed out. Reconnect or refresh the plugin page.", ru: "Время подключения к AstrBot истекло. Повторите подключение или обновите страницу." },
    "bridge.connecting":  { zh: "正在连接 AstrBot…", en: "Connecting to AstrBot…", ru: "Подключение к AstrBot…" },
    "bridge.retry":       { zh: "重新连接", en: "Reconnect", ru: "Подключиться снова" },
    "profile.contact.open": { zh: "展开档案", en: "Open profile", ru: "Открыть профиль" },
    "profile.lifecycle.quarantined": { zh: "暂停采用", en: "Adoption paused", ru: "Использование приостановлено" },
    "profile.quarantine.manage": { zh: "管理采用状态", en: "Manage adoption", ru: "Управлять использованием" },
    "profile.quarantine.pause": { zh: "暂停采用", en: "Pause adoption", ru: "Приостановить использование" },
    "profile.quarantine.resume": { zh: "恢复采用", en: "Resume adoption", ru: "Возобновить использование" },
    "profile.quarantine.hint": { zh: "暂停只停止采用，保留原值及证据。普通编辑、来源恢复和候选审核不会解除暂停。", en: "Pausing stops adoption and preserves the value and evidence. Edits, source restoration and proposal review do not resume it.", ru: "Пауза прекращает использование, сохраняя значение и доказательства. Изменения, восстановление источника и проверка предложений не снимают паузу." },
    "profile.quarantine.reason": { zh: "暂停原因（可选）", en: "Pause reason (optional)", ru: "Причина паузы (необязательно)" },
    "profile.quarantine.reasonHint": { zh: "例如：来源不足，等待核实", en: "For example: insufficient source, awaiting review", ru: "Например: недостаточный источник, требуется проверка" },
    "profile.quarantine.noReason": { zh: "未填写原因", en: "No reason provided", ru: "Причина не указана" },
    "profile.quarantine.history": { zh: "采用状态记录", en: "Adoption history", ru: "История использования" },
    "profile.quarantine.action.quarantined": { zh: "人工暂停采用", en: "Administrator paused adoption", ru: "Администратор приостановил использование" },
    "profile.quarantine.action.resumed": { zh: "人工恢复采用", en: "Administrator resumed adoption", ru: "Администратор возобновил использование" },
    "profile.quarantine.confirmTitle.pause": { zh: "确认暂停采用？", en: "Pause adoption?", ru: "Приостановить использование?" },
    "profile.quarantine.confirmTitle.resume": { zh: "确认恢复采用？", en: "Resume adoption?", ru: "Возобновить использование?" },
    "profile.quarantine.confirm.pause": { zh: "“{0}”将停止注入对话，保留原值、来源和历史。暂停不判定资料真假，恢复需要独立人工操作。", en: "“{0}” will stop being injected into conversations. Its value, sources and history remain. Pausing does not decide whether it is true; resuming requires a separate administrator action.", ru: "«{0}» перестанет добавляться в разговоры. Значение, источники и история сохраняются. Пауза не определяет истинность; возобновление требует отдельного действия администратора." },
    "profile.quarantine.confirm.resume": { zh: "“{0}”将重新允许采用。恢复不代表自动核实真假；过期或没有有效来源的条目仍不会注入。", en: "“{0}” will be eligible for adoption again. Resuming does not verify its truth. Expired facts or facts without active sources remain excluded.", ru: "«{0}» снова можно будет использовать. Возобновление не подтверждает истинность. Просроченные факты и факты без активных источников по-прежнему исключены." },
    "profile.quarantine.saved.pause": { zh: "已暂停采用，原值及证据已保留", en: "Adoption paused; value and evidence preserved", ru: "Использование приостановлено; значение и доказательства сохранены" },
    "profile.quarantine.saved.resume": { zh: "已恢复采用，仍受有效来源和过期时间约束", en: "Adoption resumed, subject to active sources and expiry", ru: "Использование возобновлено с учётом активных источников и срока" },
    "profile.title": { zh: "标题 / 标签（可选）", en: "Title / label (optional)", ru: "Название / метка (необязательно)" },
    "profile.titleHint": { zh: "留空使用通用标题", en: "Leave blank to use the default title", ru: "Оставьте пустым для стандартного названия" },
    "profile.contact.close": { zh: "返回人物列表", en: "Back to people", ru: "К списку пользователей" },
    "profile.contact.lastSeen": { zh: "最近见面", en: "Last seen", ru: "Последняя встреча" },
    "profile.contact.emptyPreview": { zh: "暂无有效档案，展开查看已保存的资料", en: "No active facts. Open to view saved records.", ru: "Нет актуальных фактов. Откройте сохранённые записи." },
    "profile.contact.people": { zh: "{0} 位用户", en: "{0} people", ru: "Пользователей: {0}" },
    "profile.contact.filters": { zh: "筛选与隔离设置", en: "Source and isolation filters", ru: "Фильтры источника и изоляции" },

    /* ---- Misc ---- */
    "misc.requestFailed": { zh: "请求失败", en: "Request failed", ru: "Ошибка запроса" },
    "misc.initFail":      { zh: "初始化加载失败", en: "Initialization failed", ru: "Ошибка инициализации" },
    "misc.statsFail":     { zh: "获取统计信息失败", en: "Failed to fetch stats", ru: "Не удалось получить статистику" },
    "misc.statsUnavailable":{ zh: "无法获取统计信息", en: "Stats unavailable", ru: "Статистика недоступна" },
    "misc.fetchMemoriesFail":{ zh: "获取记忆失败", en: "Failed to fetch memories", ru: "Не удалось загрузить память" },
    "misc.loadFail":      { zh: "加载失败", en: "Load failed", ru: "Ошибка загрузки" },
    "misc.systemFail":    { zh: "系统概览加载失败", en: "Failed to load system overview", ru: "Не удалось загрузить обзор системы" },

    /* ---- System ---- */
    "system.importanceDistribution":{ zh: "重要性分布", en: "Importance Distribution", ru: "Распределение важности" },
    "system.atomTypes":   { zh: "原子类型", en: "Atom Types", ru: "Типы атомов" },
    "system.activeSessions":{ zh: "活跃会话", en: "Active Sessions", ru: "Активные сессии" },
    "system.versionBackups":{ zh: "版本备份", en: "Version Backups", ru: "Резервные копии" },
    "system.noActiveSessions":{ zh: "暂无活跃会话", en: "No active sessions", ru: "Нет активных сессий" },
    "system.noSessions":  { zh: "暂无会话", en: "No sessions", ru: "Нет сессий" },
    "system.noBackups":   { zh: "暂无备份", en: "No backups", ru: "Нет резервных копий" },
    "system.noAtoms":     { zh: "暂无原子数据", en: "No atom data", ru: "Нет данных атомов" },
    "system.files":       { zh: "个文件", en: "files", ru: "файлов" },
    "system.messages":    { zh: "条消息", en: "messages", ru: "сообщений" },
    "system.lastActive":  { zh: "最后活跃", en: "Last active", ru: "Посл. активность" },
    "system.fetchFailed": { zh: "获取系统数据失败", en: "Failed to fetch system data", ru: "Не удалось получить данные системы" },
    "system.atomFactual": { zh: "事实", en: "Factual", ru: "Фактическая" },
    "system.atomEpisodic":{ zh: "事件", en: "Episodic", ru: "Эпизодическая" },
    "system.atomPreference":{ zh: "偏好", en: "Preference", ru: "Предпочтения" },
    "system.atomRelational":{ zh: "关系", en: "Relational", ru: "Связи" },
    "system.atomPlanned": { zh: "计划", en: "Planned", ru: "Планы" },
    "system.consolidationTitle":{ zh: "记忆整合", en: "Memory Consolidation", ru: "Консолидация памяти" },
    "system.consolidatedCount":{ zh: "已整合", en: "Consolidated", ru: "Консолидировано" },
    "system.consolidationRun":{ zh: "立即整合", en: "Run Now", ru: "Запустить" },
    "system.consStatus":  { zh: "状态", en: "Status", ru: "Статус" },
    "system.consTrigger": { zh: "触发", en: "Trigger", ru: "Запуск" },
    "system.consTriggerDaily":{ zh: "每日", en: "Daily", ru: "Ежедневно" },
    "system.consTriggerReflection":{ zh: "反思时", en: "On reflection", ru: "При рефлексии" },
    "system.consGranularity":{ zh: "粒度", en: "Granularity", ru: "Гранулярность" },
    "system.consGranularitySession":{ zh: "同会话", en: "Same session", ru: "По сессии" },
    "system.consGranularitySemantic":{ zh: "语义聚类", en: "Semantic", ru: "Семантическая" },
    "system.consKeep":    { zh: "旧记忆", en: "Originals", ru: "Исходные" },
    "system.consKeepArchive":{ zh: "归档", en: "Archive", ru: "Архивировать" },
    "system.consKeepDelete":{ zh: "删除", en: "Delete", ru: "Удалить" },
    "system.consRunning": { zh: "整合中...", en: "Consolidating...", ru: "Консолидация..." },
    "system.consSkipped": { zh: "已跳过（未启用或冷却中）", en: "Skipped (disabled or cooling down)", ru: "Пропущено (отключено или охлаждение)" },
    "system.consResult":  { zh: "整合完成：{0} 组、合并 {1} 条、归档 {2}、删除 {3}、失败 {4}", en: "Done: {0} groups, {1} merged, {2} archived, {3} deleted, {4} failed", ru: "Готово: групп {0}, объединено {1}, архив {2}, удалено {3}, ошибок {4}" },

    /* ---- Atom labels ---- */
    "atom.entity":        { zh: "实体", en: "Entity", ru: "Сущность" },
    "atom.event":         { zh: "事件", en: "Event", ru: "Событие" },
    "atom.preference":    { zh: "偏好", en: "Preference", ru: "Предпочтение" },
    "atom.topic":         { zh: "主题", en: "Topic", ru: "Тема" },

    /* ---- Memory Detail ---- */
    "detail.viewTitle":   { zh: "记忆详情", en: "Memory Detail", ru: "Детали памяти" },
    "detail.editTitle":   { zh: "编辑记忆", en: "Edit Memory", ru: "Редактировать память" },
    "detail.content":     { zh: "内容", en: "Content", ru: "Содержимое" },
    "detail.metadata":    { zh: "元数据", en: "Metadata", ru: "Метаданные" },
    "detail.graphContext":{ zh: "知识图谱关联", en: "Knowledge Graph Context", ru: "Контекст графа знаний" },
    "detail.keyFacts":    { zh: "关键事实", en: "Key Facts", ru: "Ключевые факты" },
    "detail.topics":      { zh: "主题", en: "Topics", ru: "Темы" },
    "detail.editHistory": { zh: "编辑历史", en: "Edit History", ru: "История изменений" },
    "detail.editBtn":     { zh: "编辑", en: "Edit", ru: "Редактировать" },
    "detail.resummarizeBtn":{ zh: "重新总结", en: "Re-summarize", ru: "Пересуммировать" },
    "detail.sourceMessages":{ zh: "原始消息（{0} 条）", en: "Source messages ({0})", ru: "Исходные сообщения ({0})" },
    "detail.consolidatedFrom":{ zh: "来源记忆（整合自 {0} 条）", en: "Consolidated from {0} memories", ru: "Объединено из {0} памятей" },
    "detail.resummarizeSuccess":{ zh: "已重新总结（新 ID：{0}）", en: "Re-summarized (new ID: {0})", ru: "Пересуммировано (новый ID: {0})" },
    "detail.resummarizeFailed":{ zh: "重新总结失败", en: "Failed to re-summarize", ru: "Не удалось пересуммировать" },
    "detail.deleteBtn":   { zh: "删除", en: "Delete", ru: "Удалить" },
    "detail.saveBtn":     { zh: "保存修改", en: "Save Changes", ru: "Сохранить" },
    "detail.cancelBtn":   { zh: "取消", en: "Cancel", ru: "Отмена" },
    "detail.memoryTitle": { zh: "记忆 #{0}", en: "Memory #{0}", ru: "Память #{0}" },
    "detail.editingTitle":{ zh: "正在编辑记忆 #{0}", en: "Editing Memory #{0}", ru: "Редактирование памяти #{0}" },
    "detail.sessionId":   { zh: "会话 ID", en: "Session ID", ru: "ID сессии" },
    "detail.personaId":   { zh: "人格 ID", en: "Persona ID", ru: "ID персоны" },
    "detail.updated":     { zh: "更新时间", en: "Updated", ru: "Обновлено" },
    "detail.updateReason":{ zh: "更新原因（可选）", en: "Update Reason (optional)", ru: "Причина обновления (опц.)" },
    "detail.reasonPh":    { zh: "说明本次更新的原因", en: "Why this update?", ru: "Причина обновления" },
    "detail.contentHint": { zh: "编辑内容、主题或关键事实将创建新记忆（ID会变更）", en: "Editing content, topics, or key facts creates a new memory (ID will change).", ru: "Изменение содержимого, тем или ключевых фактов создаст новую память (ID изменится)." },
    "detail.noGraphData": { zh: "暂无图谱数据", en: "No graph data", ru: "Нет данных графа" },
    "detail.noChanges":   { zh: "没有检测到修改", en: "No changes", ru: "Нет изменений" },
    "detail.contentRequired":{ zh: "记忆内容不能为空", en: "Memory content cannot be empty", ru: "Содержимое памяти не может быть пустым" },
    "detail.contentUpdated":{ zh: "内容已更新（新 ID：{0}）", en: "Content updated (new ID: {0})", ru: "Содержимое обновлено (новый ID: {0})" },
    "detail.topicsUpdated":{ zh: "主题已更新", en: "Topics updated", ru: "Темы обновлены" },
    "detail.keyFactsUpdated":{ zh: "关键事实已更新", en: "Key facts updated", ru: "Ключевые факты обновлены" },
    "detail.statusUpdated":{ zh: "状态 → {0}", en: "Status → {0}", ru: "Статус → {0}" },
    "detail.typeUpdated": { zh: "类型 → {0}", en: "Type → {0}", ru: "Тип → {0}" },
    "detail.importanceUpdated":{ zh: "重要性 → {0}", en: "Importance → {0}", ru: "Важность → {0}" },
    "detail.nodeMemories":{ zh: "关联记忆", en: "Memories", ru: "Память" },
    "detail.nodeDegree":  { zh: "连接度", en: "Degree", ru: "Степень" },
    "detail.nodeEntries": { zh: "条目", en: "Entries", ru: "Записи" },
    "detail.nodeWeight":  { zh: "权重", en: "Weight", ru: "Вес" },

    /* ---- Confirm dialog ---- */
    "memory.deleteFailed":{ zh: "删除记忆失败", en: "Failed to delete memory", ru: "Не удалось удалить память" },

    /* ---- Graph 2D ---- */
    "graph2d.noData":     { zh: "暂无图谱数据", en: "No graph data available", ru: "Нет данных графа" },
    "graph2d.loading":    { zh: "加载图谱中...", en: "Loading graph...", ru: "Загрузка графа..." },
    "graph2d.moduleFail": { zh: "2D 图谱模块未加载，请刷新页面重试。", en: "2D graph module not loaded. Refresh and retry.", ru: "2D модуль графа не загружен. Обновите страницу." },

    /* ---- Prompt Management ---- */
    "prompt.fetchFailed":   { zh: "加载提示词列表失败", en: "Failed to load prompts", ru: "Не удалось загрузить промпты" },
    "prompt.noPrompts":     { zh: "暂无提示词数据", en: "No prompt data", ru: "Нет данных промптов" },
    "prompt.customized":    { zh: "已自定义", en: "Customized", ru: "Изменён" },
    "prompt.variables":     { zh: "可用变量", en: "Variables", ru: "Переменные" },
    "prompt.edit":          { zh: "编辑", en: "Edit", ru: "Редактировать" },
    "prompt.editTitle":     { zh: "编辑提示词", en: "Edit Prompt", ru: "Редактировать промпт" },
    "prompt.customizedStatus": { zh: "（已自定义）", en: "(Customized)", ru: "(Изменён)" },
    "prompt.defaultStatus": { zh: "（使用默认）", en: "(Default)", ru: "(По умолчанию)" },
    "prompt.saved":         { zh: "提示词已保存", en: "Prompt saved", ru: "Промпт сохранён" },
    "prompt.saveFailed":    { zh: "保存提示词失败", en: "Failed to save prompt", ru: "Не удалось сохранить промпт" },
    "prompt.loadFailed":    { zh: "加载提示词详情失败", en: "Failed to load prompt detail", ru: "Не удалось загрузить промпт" },
    "prompt.reset":         { zh: "恢复默认", en: "Reset to Default", ru: "Сбросить" },
    "prompt.resetConfirm":  { zh: "确认恢复默认？当前自定义内容将丢失。", en: "Reset to default? Custom content will be lost.", ru: "Сбросить до значения по умолчанию? Изменения будут потеряны." },
    "prompt.resetDone":     { zh: "已恢复为默认值", en: "Reset to default", ru: "Сброшено" },
    "prompt.resetFailed":   { zh: "恢复默认失败", en: "Failed to reset prompt", ru: "Не удалось сбросить промпт" },
    "prompt.defaultFilled": { zh: "已填充默认内容，请点击保存以确认", en: "Default content loaded. Click Save to confirm.", ru: "Содержимое по умолчанию загружено. Нажмите Сохранить." },
    "prompt.defaultFilledStatus": { zh: "（待保存：默认内容）", en: "(Pending: default content)", ru: "(Ожидает: по умолчанию)" },
    "prompt.warningTitle": { zh: "注意", en: "Important", ru: "Внимание" },
    "prompt.warningText": { zh: "以下提示词控制着 LLM 的记忆总结和注入行为。标注 JSON 的模板必须保留 JSON 输出格式要求，否则记忆功能将失效。修改前请确保理解每个模板的作用。", en: "These prompts control LLM memory summarization and injection. Templates marked JSON MUST preserve JSON output format requirements, otherwise memory functionality will break.", ru: "Эти промпты управляют поведением LLM. Шаблоны с пометкой JSON ДОЛЖНЫ сохранять требования к формату JSON." },
    "prompt.jsonRequired": { zh: "此模板必须要求 LLM 输出 JSON 格式，修改可能导致记忆功能失效", en: "This template MUST require JSON output from the LLM. Modifying may break memory.", ru: "Этот шаблон ДОЛЖЕН требовать вывод JSON от LLM." },
  };

  /* ---- Engine ---- */
  let currentLang = "zh";

  function getBridgeLocale() {
    try {
      const bridge = window.AstrBotPluginPage || window.AstrBotPluginView;
      if (bridge) {
        const ctx = bridge.getContext();
        if (ctx && ctx.locale) {
          const lang = String(ctx.locale).split("-")[0];
          if (SUPPORTED.includes(lang)) return lang;
        }
      }
    } catch (_) { /* ignore */ }
    return null;
  }

  function detectLanguage() {
    try {
      const params = new URLSearchParams(window.location.search);
      const langParam = params.get("lang");
      if (langParam && SUPPORTED.includes(langParam)) {
        urlLanguageOverride = true;
        return langParam;
      }
    } catch (_) { /* ignore */ }

    try {
      const stored = localStorage.getItem(LANG_KEY);
      if (stored && SUPPORTED.includes(stored)) return stored;
    } catch (_) { /* ignore */ }

    const bridgeLocale = getBridgeLocale();
    if (bridgeLocale) return bridgeLocale;

    try {
      const nav = (navigator.language || "").split("-")[0];
      if (SUPPORTED.includes(nav)) return nav;
    } catch (_) { /* ignore */ }

    return "zh";
  }

  function listenBridgeLocale() {
    try {
      const bridge = window.AstrBotPluginPage || window.AstrBotPluginView;
      if (!bridge || typeof bridge.onContext !== "function") return;
      bridge.onContext(function (ctx) {
        if (!ctx || !ctx.locale) return;
        const lang = String(ctx.locale).split("-")[0];
        let hasLocalOverride = false;
        try {
          hasLocalOverride = SUPPORTED.includes(localStorage.getItem(LANG_KEY));
        } catch (_) { /* ignore */ }
        if (!urlLanguageOverride && !hasLocalOverride && SUPPORTED.includes(lang) && lang !== currentLang) {
          window.setLanguage(lang, { persist: false, source: "bridge" });
        }
      });
    } catch (_) { /* ignore */ }
  }

  /**
   * @param {string} key
   * @param {...(string|number)} args - positional replacements for {0}, {1}, ...
   */
  window.t = function (key, ...args) {
    const entry = MSG[key];
    let template = entry ? (entry[currentLang] || entry.zh || key) : key;
    args.forEach((arg, i) => {
      template = template.replace(new RegExp("\\{" + i + "\\}", "g"), String(arg ?? ""));
    });
    return template;
  };

  window.setLanguage = function (lang, options = {}) {
    if (!SUPPORTED.includes(lang)) return;
    currentLang = lang;
    if (options.persist !== false) {
      try { localStorage.setItem(LANG_KEY, lang); } catch (_) { /* ignore */ }
    }
    document.documentElement.setAttribute("lang", lang === "zh" ? "zh-CN" : lang === "ru" ? "ru" : "en");
    applyI18n();
    window.dispatchEvent(new CustomEvent("languagechange", { detail: { lang, source: options.source || "local" } }));
  };

  window.getLanguage = function () {
    return currentLang;
  };

  /**
   * 对外暴露 storage 命名空间，保证 key 只有一处定义（app.js 复用）。
   * 漏改一处就会丢语言/主题设置，因此不要在别处写字面量 key。
   */
  window.AnamStorage = Object.freeze({
    prefix: STORAGE_PREFIX,
    key: (name) => STORAGE_PREFIX + name,
    langKey: LANG_KEY,
  });

  function applyI18n() {
    // data-i18n → textContent
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = window.t(el.getAttribute("data-i18n"));
    });
    // data-i18n-placeholder → placeholder
    document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      el.setAttribute("placeholder", window.t(el.getAttribute("data-i18n-placeholder")));
    });
    // data-i18n-title → title
    document.querySelectorAll("[data-i18n-title]").forEach((el) => {
      el.setAttribute("title", window.t(el.getAttribute("data-i18n-title")));
    });
    // data-i18n-aria → aria-label
    document.querySelectorAll("[data-i18n-aria]").forEach((el) => {
      el.setAttribute("aria-label", window.t(el.getAttribute("data-i18n-aria")));
    });
  }

  // bootstrap
  currentLang = detectLanguage();
  document.documentElement.setAttribute("lang", currentLang === "zh" ? "zh-CN" : currentLang === "ru" ? "ru" : "en");
  document.addEventListener("DOMContentLoaded", () => {
    applyI18n();
    listenBridgeLocale();
  });
})();
