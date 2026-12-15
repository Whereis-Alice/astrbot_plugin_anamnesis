import { esc, normalizeImportance, statusLabel } from "./utils.js";

const t = (key, ...values) => esc(window.t(key, ...values));
const list = data => Array.isArray(data) ? data : [];
const count = value => value == null || !Number.isFinite(Number(value)) ? "—" : Number(value).toLocaleString();
const date = value => {
  if (!value) return "—";
  const n = Number(value);
  const result = new Date(Number.isFinite(n) ? n * (n < 1e12 ? 1000 : 1) : value);
  return Number.isNaN(result.getTime()) ? "—" : result.toLocaleString();
};
const empty = (key = "diag.empty") => `<p class="diag-state">${t(key)}</p>`;
const button = (action, label, attrs = "") =>
  `<button type="button" class="btn btn-secondary btn-sm" data-diag-action="${action}" ${attrs}>${label}</button>`;
const row = cells => `<tr>${cells.map(cell => `<td>${cell}</td>`).join("")}</tr>`;
const table = (keys, rows, emptyKey) => rows.length ? `
  <div class="diag-table-wrap"><table class="data-table diag-table">
    <thead><tr>${keys.map(key => `<th scope="col">${t(key)}</th>`).join("")}</tr></thead>
    <tbody>${rows.join("")}</tbody></table></div>` : empty(emptyKey);
const dl = entries => `<dl class="diag-dl">${entries.filter(entry => entry && entry[1] != null && entry[1] !== "")
  .map(([key, value]) => `<dt>${t(key)}</dt><dd>${esc(value)}</dd>`).join("")}</dl>`;
const ids = items => list(items).map(item => item?.id ?? item).join(", ");
const lookup = id => button("lineage", "#" + esc(id), `data-memory-id="${esc(id)}"`);
const lookupList = items => list(items).map(lookup).join(" ") || t("runtime.none");

function renderLineage(page) {
  if (page.lineageLoading) return empty("diag.loading");
  if (page.lineageError) return `<div id="diag-lineage" tabindex="-1" class="request-feedback is-error" role="alert">
    <span>${esc(page.lineageError)}</span>${button("lineage-close", t("common.close"))}</div>`;
  if (!page.lineage) return "";
  const { memoryId, memory = {}, sources = {}, supersedes = {}, links = {}, traces } = page.lineage;
  const graph = page.lineage.graph || {};
  const meta = memory.metadata || {};
  const windows = sources.source_windows?.length ? sources.source_windows : sources.source_window;
  const messages = list(sources.messages);
  const nodes = list(graph.nodes || graph.node_ids);
  return `<section class="diag-panel" id="diag-lineage" tabindex="-1">
    <div class="diag-panel-head"><h3>${t("diag.lineageTitle", memoryId)}</h3>
      ${button("lineage-close", t("common.close"))}</div>
    ${dl([
      ["diag.summary", meta.persona_summary || memory.summary || memory.text || "—"],
      ["diag.importance", memory.importance ?? meta.importance],
      ["diag.status", statusLabel(memory.status || meta.status || "—")],
      ["diag.createdAt", date(memory.created_at || memory.create_time || meta.create_time)],
      ["diag.window", windows && JSON.stringify(windows)],
      ["diag.supersedes", [...new Set([...list(supersedes.of), ...list(supersedes.chain)].map(item => item?.id ?? item))].join(" → ")],
      ["diag.supersededBy", supersedes.superseded_by],
      ["diag.previous", links.previous_id], ["diag.parent", links.parent_memory_id],
      ["diag.related", ids(links.related_ids)], ["diag.consolidated", ids(links.consolidated_from)],
    ])}
    <h4>${t("diag.sources")}</h4>
    ${messages.length ? `<ul class="diag-list">${messages.map(message => `
      <li><span class="diag-meta">${esc(date(message.timestamp))} ${esc(message.sender_name || "")}</span>
          ${esc(message.content || message.text || message.message || "")}</li>`).join("")}</ul>` : empty()}
    <h4>${t("diag.graphSummary")}</h4>
    <p class="diag-meta">${t("diag.graphCounts", graph.node_count ?? nodes.length, graph.edge_count ?? list(graph.edges || graph.edge_ids).length)}</p>
    <div class="diag-chips">${nodes.slice(0, 20).map(node => `<span class="diag-chip">${esc(node?.label ?? node?.name ?? node?.id ?? node)}</span>`).join("")}</div>
    <h4>${t("diag.traceHits")}</h4>
    ${list(traces).length ? `<ul class="diag-list">${traces.map(trace => `<li>${esc(date(trace.timestamp))} · ${esc(trace.session_id || trace.scope || trace.id)} · ${esc(trace.status || "—")}</li>`).join("")}</ul>` : empty()}
  </section>`;
}

function strategy(trace) {
  const labels = { image_caption: "runtime.strategy.image", followup_continuity: "runtime.strategy.followup", current_query: "runtime.strategy.current" };
  return t(labels[trace.strategy] || "runtime.strategy.unknown");
}

function renderTraceDetail(trace) {
  if (!trace) return "";
  const candidates = list(trace.candidates).map(item => {
    const scores = Object.entries(item.scores || {}).filter(([, value]) => value != null)
      .map(([name, value]) => `${name} ${value}`).join(" · ");
    return row([lookup(item.id), esc(item.score ?? "—"), esc(scores || "—")]);
  });
  return `<section class="diag-panel" tabindex="-1" id="diag-trace-detail">
    <div class="diag-panel-head"><h3>${t("diag.detail")} · ${strategy(trace)}</h3>
      ${button("trace-close", t("common.close"))}</div>
    ${dl([
      ["runtime.session", trace.session_id], ["diag.scope", trace.scope], ["diag.persona", trace.persona_id],
      ["runtime.reason", trace.reason], ["runtime.errorType", trace.error_type],
      ["runtime.inputLength", `${trace.input_query_chars ?? 0} → ${trace.query_chars ?? 0}`],
      ["runtime.injectionMethod", trace.injection_method], ["diag.imageCount", trace.image_caption_count],
      ["runtime.followups", ids(trace.followup_ids)], ["diag.episodes", ids(trace.episode_ids)],
      ["diag.timeRange", trace.temporal?.time_range && JSON.stringify(trace.temporal.time_range)],
    ])}
    <h4>${t("runtime.injected")} · ${t("diag.chars", trace.injection_chars || 0)}</h4>
    <div class="diag-chips">${lookupList(trace.injected_ids)}</div>
    <h4>${t("runtime.candidates")}</h4>
    ${table(["diag.memoryId", "recall.fusedScore", "recall.scoreRoutes"], candidates)}
  </section>`;
}

function renderTraces(page, data) {
  const traces = list(data.traces);
  const rows = traces.map((trace, index) => row([
    button("trace-open", esc(date(trace.timestamp)), `data-index="${index}"`),
    esc(trace.session_id || trace.scope || "—"), strategy(trace),
    esc(trace.status || "—"), count(list(trace.candidates).length),
    count(list(trace.injected_ids).length), esc(trace.elapsed_ms ?? "—") + " ms",
  ]));
  const records = t("diag.records", data.total_records ?? traces.length);
  const status = data.enabled == null ? "" : t(data.enabled ? "diag.recorderOn" : "diag.recorderOff") + " · ";
  return `<div class="diag-toolbar">
    <form id="diag-trace-form" class="diag-actions">
      <label class="diag-field"><span>${t("diag.limit")}</span>
        <select class="input input-sm" id="diag-trace-limit">${[10, 20, 50, 100].map(n =>
          `<option value="${n}"${n === page.traceLimit ? " selected" : ""}>${n}</option>`).join("")}</select></label>
      <label class="diag-field"><span>${t("diag.sessionOptional")}</span>
        <input id="diag-trace-session" type="search" class="input input-sm" maxlength="512" value="${esc(page.traceSession)}" placeholder="qq:GroupMessage:…"></label>
      <button type="submit" class="btn btn-secondary btn-sm">${t("common.search")}</button>
    </form>
    <form id="diag-lineage-form" class="diag-actions">
      <label class="diag-field"><span>${t("diag.memoryId")}</span>
        <input id="diag-lineage-memory" class="input input-sm" maxlength="20" inputmode="numeric" required value="${esc(page.lineageId)}"></label>
      <button type="submit" class="btn btn-secondary btn-sm">${t("diag.lineageSearch")}</button>
    </form></div>
    <p class="diag-hint">${status}${records} · ${t("diag.persistOff")} · ${t("diag.selectTrace")}</p>
    ${renderLineage(page)}${renderTraceDetail(page.traceDetail)}
    ${table(["diag.time", "diag.scope", "diag.strategy", "diag.status", "runtime.candidates", "runtime.injected", "diag.duration"], rows, data.enabled === false ? "diag.traceDisabled" : "diag.tracesEmpty")}`;
}

function renderChannels(page, data, limit) {
  const current = page.channel ? page.memoryPage : page.channelPage;
  const more = data.has_more ?? current * limit < data.total;
  const pager = `<div class="diag-actions">
    ${button("prev", t("pagination.prev"), current === 1 ? "disabled" : "")}
    <span class="diag-status">${current} · ${t("diag.records", count(data.total))}</span>
    ${button("next", t("pagination.next"), more ? "" : "disabled")}</div>`;
  if (!page.channel) {
    const rows = list(data.channels).map((channel, index) => row([
      button("channel-open", esc(channel.group_name || channel.channel_id || channel.scope), `data-index="${index}"`),
      esc(channel.platform || "—"), esc(channel.channel_id || channel.scope),
      count(channel.memory_count), esc(date(channel.latest_create_time)),
    ]));
    return `<form class="diag-toolbar" id="diag-channel-form">
      <label class="diag-field"><span>${t("filter.groupsQuery")}</span>
        <input type="search" id="diag-channel-query" class="input" maxlength="120" value="${esc(page.channelQuery)}"></label>
      <button type="submit" class="btn btn-secondary btn-sm">${t("common.search")}</button>
    </form>
    ${table(["diag.channel", "diag.platform", "diag.channelId", "diag.memoryCount", "diag.latest"], rows, "diag.channelsEmpty")}${pager}`;
  }
  const rows = list(data.items).map(item => {
    const meta = item.metadata || {};
    const importance = meta.importance ?? item.importance;
    return row([
      lookup(item.id ?? item.memory_id), esc(String(meta.persona_summary || item.summary || item.text || item.content || "").slice(0, 160)),
      importance == null ? "—" : normalizeImportance(importance).toFixed(1), esc(date(meta.create_time ?? item.created_at)),
    ]);
  });
  return `<div class="diag-panel-head"><h3>${t("diag.groupRecords", page.channel.group_name || page.channel.scope)}</h3>
    ${button("channel-back", t("diag.back"))}</div>
    ${renderLineage(page)}
    ${table(["diag.memoryId", "diag.preview", "diag.importance", "diag.createdAt"], rows, "diag.groupRecordsEmpty")}${pager}`;
}

function renderExternal({ service, records, serviceError, auditError }) {
  const status = ["available", "enabled", "registered"].map((field, index) => {
    const label = ["runtime.serviceAvailable", "runtime.serviceEnabled", "runtime.serviceRegistered"][index];
    return `<span class="diag-chip">${t(label)} · ${t(service?.[field] ? "common.yes" : "common.no")}</span>`;
  }).join("");
  const grants = list(service?.grants).map(grant => row([
    esc(grant.label || window.t("runtime.unnamedGrant")), esc(grant.origin), esc(grant.persona_id),
    t(grant.background ? "diag.background" : "diag.currentMessage"), esc(date(grant.expires_at)),
  ]));
  const audit = list(records).map(record => row([
    esc(date(record.created_at)), esc(record.action), esc(record.grant_id || "—"), esc(record.status),
  ]));
  return `<section class="diag-panel">
    <div class="diag-panel-head"><h3>${t("runtime.serviceTitle")}</h3>
    ${button("grants", t("diag.manageGrants"))}</div>
    ${service ? `<div class="diag-chips">${status}</div>` : ""}
    ${serviceError || service?.error ? `<p role="alert">${esc(serviceError || service.error)}</p>` :
      table(["diag.name", "diag.scope", "diag.persona", "diag.mode", "runtime.expires"], grants, "runtime.noGrants")}
  </section>
  <section class="diag-panel"><h3>${t("diag.audit")}</h3>
    ${auditError ? `<p role="alert">${esc(auditError)}</p>` : table(["diag.time", "diag.action", "diag.grantId", "diag.status"], audit, "diag.auditEmpty")}
  </section>`;
}

function renderUsage(data) {
  const usage = data.usage || {};
  const providers = Object.entries(usage.providers || {}).sort((a, b) => Number(b[1]) - Number(a[1]));
  const cards = [
    ["diag.usageCalls", usage.calls], ["diag.usageInput", usage.input_tokens],
    ["diag.usageOutput", usage.output_tokens], ["diag.usageTotal", usage.total_tokens],
    ["diag.usageEstimated", usage.estimated_calls], ["diag.usageFallback", usage.fallback_calls],
  ];
  return `<p class="diag-hint">${t("diag.usageHint")}</p>
    <div class="diag-cards">${cards.map(([label, n]) => `<div class="diag-card">
      <span class="diag-card-label">${t(label)}</span><strong class="diag-card-value">${count(n)}</strong>
    </div>`).join("")}</div>
    <section class="diag-panel"><h3>${t("diag.usageProviders")}</h3>
      ${table(["diag.provider", "diag.usageCalls"], providers.map(([id, n]) => row([esc(id), count(n)])), "diag.usageEmpty")}
      ${list(data.fallback_provider_ids).length ? `<p class="diag-meta">${t("diag.usageFallbackChain")} · ${esc(data.fallback_provider_ids.join(" → "))}</p>` : ""}
      ${data.timeout_seconds != null ? `<p class="diag-meta">${t("diag.usageTimeout")} · ${t("diag.seconds", data.timeout_seconds)}</p>` : ""}
    </section>`;
}

export function renderPanel(page, limit) {
  const data = page.data || {};
  if (page.activeTab === "traces") return renderTraces(page, data);
  if (page.activeTab === "channels") return renderChannels(page, data, limit);
  if (page.activeTab === "external") return renderExternal(data);
  return renderUsage(data);
}
