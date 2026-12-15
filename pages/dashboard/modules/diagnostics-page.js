import { esc } from "./utils.js";
import { renderPanel } from "./diagnostics-renderers.js";

const TABS = { traces: "diag.tabTraces", channels: "diag.tabChannels", external: "diag.tabExternal", usage: "diag.tabUsage" };
const CHANNEL_LIMIT = 30;
const MEMORY_LIMIT = 20;

/** Fetch only the active diagnostic. Drop late responses after navigation or a newer filter. */
export class DiagnosticsPage {
  constructor(api, openGrants) {
    this.api = api;
    this.openGrants = openGrants;
    this.activeTab = "traces";
    this.traceLimit = 20;
    this.traceSession = "";
    this.channelQuery = "";
    this.channelPage = 1;
    this.memoryPage = 1;
    this.lineageId = "";
    this.requestId = 0;
    this.lineageRequestId = 0;
  }

  init() {
    this.root = document.getElementById("diagnostics-content");
    if (!this.root) return;
    this.refresh = document.getElementById("diagnostics-refresh");
    this.refresh?.addEventListener("click", () => this.fetch());
    this.root.addEventListener("click", event => this.onClick(event));
    this.root.addEventListener("keydown", event => this.onKeydown(event));
    this.root.addEventListener("input", ({ target }) => {
      if (target.id === "diag-channel-query") this.channelQuery = target.value;
      if (target.id === "diag-trace-session") this.traceSession = target.value;
      if (target.id === "diag-lineage-memory") this.lineageId = target.value;
    });
    this.root.addEventListener("change", ({ target }) => {
      if (target.id === "diag-trace-limit") {
        this.traceLimit = Number(target.value);
        this.fetch();
      }
    });
    this.root.addEventListener("submit", event => {
      event.preventDefault();
      if (event.target.id === "diag-lineage-form") return this.loadLineage(this.lineageId);
      if (event.target.id === "diag-channel-form") this.channelPage = 1;
      this.fetch();
    });
  }

  clearDetails() {
    ++this.lineageRequestId;
    this.lineage = this.traceDetail = null;
    this.lineageError = "";
    this.lineageLoading = false;
  }

  leave() {
    ++this.requestId;
    this.clearDetails();
    this.data = this.channel = null;
    this.loading = false;
    this.error = "";
    if (this.root) this.root.textContent = "";
  }

  async read() {
    switch (this.activeTab) {
      case "traces": {
        const params = { limit: this.traceLimit, details: 1 };
        if (this.traceSession.trim()) params.session_id = this.traceSession.trim();
        const data = await this.api.get("runtime/traces", params);
        return Array.isArray(data) ? { traces: data } : data;
      }
      case "channels": {
        if (!this.channel) return this.api.get("channels", {
          q: this.channelQuery.trim(), limit: CHANNEL_LIMIT, offset: (this.channelPage - 1) * CHANNEL_LIMIT,
        });
        const { group, scope } = this.channel;
        if (!group && !scope) throw new Error(window.t("diag.loadFailed"));
        return this.api.get("memories", {
          ...(group ? { group } : { session_id: scope }),
          status: "active", page: this.memoryPage, page_size: MEMORY_LIMIT,
        });
      }
      case "external": {
        const [status, audit] = await Promise.allSettled([
          this.api.get("runtime/status"), this.api.get("external/audit", { limit: 50 }),
        ]);
        if (status.status === "rejected" && audit.status === "rejected") throw status.reason;
        return {
          service: status.value?.service, records: audit.value?.records,
          serviceError: status.reason?.message, auditError: audit.reason?.message,
        };
      }
      case "usage": return this.api.get("usage");
    }
  }

  async fetch() {
    const request = ++this.requestId;
    this.clearDetails();
    this.data = null;
    this.error = "";
    this.loading = true;
    this.render();
    try {
      const data = await this.read();
      if (request === this.requestId) this.data = data || {};
    } catch (error) {
      if (request === this.requestId) this.error = error.message || window.t("diag.loadFailed");
    } finally {
      if (request === this.requestId) {
        this.loading = false;
        this.render();
      }
    }
  }

  activateTab(tab) {
    if (!Object.keys(TABS).includes(tab)) return;
    this.channel = null;
    this.activeTab = tab;
    this.lineageId = "";
    return this.fetch();
  }

  async loadLineage(value) {
    const id = String(value ?? "").trim();
    const request = ++this.lineageRequestId;
    this.lineage = null;
    this.lineageId = id;
    this.lineageError = "";
    this.lineageLoading = true;
    this.render();
    try {
      if (!/^[1-9]\d{0,18}$/.test(id)) throw new Error(window.t("diag.invalidMemoryId"));
      const data = await this.api.get("memories/lineage", { id });
      if (request === this.lineageRequestId) this.lineage = { ...data, memoryId: id };
    } catch (error) {
      if (request === this.lineageRequestId) this.lineageError = error.message || window.t("diag.loadFailed");
    } finally {
      if (request === this.lineageRequestId) {
        this.lineageLoading = false;
        this.render();
        this.root?.querySelector("#diag-lineage")?.focus();
      }
    }
  }

  onKeydown(event) {
    const tab = event.target.dataset?.diagTab;
    if (!tab) return;
    const keys = Object.keys(TABS), index = keys.indexOf(tab);
    const next = {
      ArrowLeft: (index + keys.length - 1) % keys.length,
      ArrowRight: (index + 1) % keys.length, Home: 0, End: keys.length - 1,
    }[event.key];
    if (next == null) return;
    event.preventDefault();
    this.activateTab(keys[next]);
  }

  onClick(event) {
    const button = event.target.closest("[data-diag-action]");
    if (!button) return;
    const { diagAction, diagTab, index, memoryId } = button.dataset;
    switch (diagAction) {
      case "tab": return this.activateTab(diagTab);
      case "refresh": return this.fetch();
      case "lineage": return this.loadLineage(memoryId);
      case "lineage-close":
        ++this.lineageRequestId;
        this.lineage = null;
        this.lineageError = "";
        this.lineageLoading = false;
        this.render();
        return;
      case "trace-open":
        this.clearDetails();
        this.traceDetail = this.data?.traces?.[index];
        this.render();
        this.root.querySelector("#diag-trace-detail")?.focus();
        return;
      case "trace-close":
        this.clearDetails();
        this.render();
        return;
      case "channel-open":
        this.channel = this.data?.channels?.[index];
        this.memoryPage = 1;
        return this.fetch();
      case "channel-back":
        this.channel = null;
        return this.fetch();
      case "prev":
      case "next": {
        const field = this.channel ? "memoryPage" : "channelPage";
        this[field] = Math.max(1, this[field] + (diagAction === "next" ? 1 : -1));
        return this.fetch();
      }
      case "grants": return this.openGrants();
    }
  }

  render() {
    if (!this.root) return;
    const t = window.t;
    const focusTab = Boolean(document.activeElement?.dataset?.diagTab);
    const tabs = Object.entries(TABS).map(([tab, key]) => {
      const selected = tab === this.activeTab;
      return `<button type="button" class="diag-tab" role="tab" id="diag-tab-${tab}"
        aria-selected="${selected}" aria-controls="diag-panel" tabindex="${selected ? 0 : -1}"
        data-diag-action="tab" data-diag-tab="${tab}">${esc(t(key))}</button>`;
    }).join("");
    let body;
    if (this.loading) body = `<p class="diag-state" role="status">${esc(t("diag.loading"))}</p>`;
    else if (this.error) body = `<div class="request-feedback is-error" role="alert"><span>${esc(this.error)}</span>
      <button type="button" class="btn btn-secondary btn-sm" data-diag-action="refresh">${esc(t("common.retry"))}</button>
      ${this.channel ? `<button type="button" class="btn btn-secondary btn-sm" data-diag-action="channel-back">${esc(t("diag.back"))}</button>` : ""}</div>`;
    else body = renderPanel(this, this.channel ? MEMORY_LIMIT : CHANNEL_LIMIT);
    this.root.innerHTML = `<div class="diag-tabs" role="tablist" aria-label="${esc(t("nav.diagnostics"))}">${tabs}</div>
      <div id="diag-panel" role="tabpanel" aria-labelledby="diag-tab-${this.activeTab}" aria-busy="${this.loading}">${body}</div>`;
    if (this.refresh) this.refresh.disabled = this.loading;
    if (focusTab) this.root.querySelector('[aria-selected="true"]')?.focus({ preventScroll: true });
    window.lmHydrateIcons?.();
  }
}
