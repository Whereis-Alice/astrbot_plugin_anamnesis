import { esc } from "./utils.js";

const tr = (key, ...args) => window.t?.(key, ...args) || key;
const asArray = value => Array.isArray(value) ? value : [];
const activeStatuses = new Set(["queued", "running", "preparing", "summarizing", "storing", "executing"]);
const safeDate = value => {
  const time = Number(value);
  return Number.isFinite(time) && time > 0 ? new Date(time * 1000).toLocaleString() : "—";
};

/** Runtime diagnostics and optional host service grants. Polling is scoped to this page. */
export class RuntimePage {
  constructor(state, api) {
    this.state = state;
    this.api = api;
    this.active = false;
    this.generation = 0;
    this.refreshSequence = 0;
    this.timer = null;
    this.busy = false;
    this.jobs = [];
    this.traces = [];
    this.grants = [];
    this.service = null;
    this.error = "";
    this.traceError = "";
    this.operationError = "";
    this.traceSession = "";
    this.tokenDialog = null;
    this.tokenValue = "";
    this.root = null;
  }

  initEventListeners() {
    this.root = document.getElementById("runtime-content");
    if (!this.root) return;
    this.root.innerHTML = `
      <div class="runtime-grid">
        <section class="runtime-card runtime-summary-card">
          <header class="runtime-card-heading"><div><h2 data-i18n="runtime.summaryTitle">${esc(tr("runtime.summaryTitle"))}</h2><p data-i18n="runtime.summaryHint">${esc(tr("runtime.summaryHint"))}</p></div></header>
          <form id="runtime-summary-form" class="runtime-form">
            <label><span data-i18n="runtime.session">${esc(tr("runtime.session"))}</span><input class="input" id="runtime-summary-session" name="session_id" type="text" maxlength="512" required autocomplete="off" placeholder="qq:GroupMessage:..." /></label>
            <label><span data-i18n="runtime.messageCount">${esc(tr("runtime.messageCount"))}</span><input class="input" id="runtime-message-count" name="message_count" type="number" min="2" max="10000" data-i18n-placeholder="runtime.messageCountHint" placeholder="${esc(tr("runtime.messageCountHint"))}" /></label>
            <button type="submit" class="btn btn-primary btn-sm" id="runtime-summary-submit" data-i18n="runtime.startSummary">${esc(tr("runtime.startSummary"))}</button>
          </form>
          <p class="runtime-feedback" id="runtime-operation-feedback" role="status"></p>
          <div class="runtime-list" id="runtime-job-list"></div>
        </section>
        <section class="runtime-card runtime-service-card">
          <header class="runtime-card-heading"><div><h2 data-i18n="runtime.serviceTitle">${esc(tr("runtime.serviceTitle"))}</h2><p data-i18n="runtime.serviceHint">${esc(tr("runtime.serviceHint"))}</p></div><span id="runtime-service-badge" class="runtime-state"></span></header>
          <form id="runtime-grant-form" class="runtime-form">
            <label><span data-i18n="runtime.origin">${esc(tr("runtime.origin"))}</span><input class="input" id="runtime-origin" type="text" maxlength="512" required autocomplete="off" placeholder="qq:GroupMessage:123456" /></label>
            <label><span data-i18n="runtime.persona">${esc(tr("runtime.persona"))}</span><input class="input" id="runtime-persona" type="text" maxlength="200" required autocomplete="off" /></label>
            <label><span data-i18n="runtime.grantLabel">${esc(tr("runtime.grantLabel"))}</span><input class="input" id="runtime-grant-label" type="text" maxlength="100" autocomplete="off" /></label>
            <label><span data-i18n="runtime.lifetime">${esc(tr("runtime.lifetime"))}</span><input class="input" id="runtime-lifetime" type="number" min="1" max="365" value="30" required /></label>
            <label class="runtime-check"><input id="runtime-background" type="checkbox" /><span data-i18n="runtime.background">${esc(tr("runtime.background"))}</span></label>
            <button type="submit" class="btn btn-primary btn-sm" id="runtime-grant-submit" data-i18n="runtime.issueGrant" disabled>${esc(tr("runtime.issueGrant"))}</button>
          </form>
          <p class="runtime-feedback" id="runtime-service-message" role="status"></p>
          <h3 data-i18n="runtime.grantsTitle">${esc(tr("runtime.grantsTitle"))}</h3>
          <div class="runtime-list" id="runtime-grant-list"></div>
        </section>
        <section class="runtime-card runtime-traces-card">
          <header class="runtime-card-heading"><div><h2 data-i18n="runtime.tracesTitle">${esc(tr("runtime.tracesTitle"))}</h2><p data-i18n="runtime.tracesHint">${esc(tr("runtime.tracesHint"))}</p></div></header>
          <form id="runtime-trace-form" class="runtime-trace-form">
            <label><span data-i18n="runtime.traceSession">${esc(tr("runtime.traceSession"))}</span><input class="input" id="runtime-trace-session" type="text" maxlength="512" autocomplete="off" /></label>
            <button type="submit" class="btn btn-secondary btn-sm" data-i18n="runtime.loadTraces">${esc(tr("runtime.loadTraces"))}</button>
          </form>
          <p class="runtime-feedback" id="runtime-trace-feedback" role="status"></p>
          <div class="runtime-list runtime-trace-list" id="runtime-trace-list"></div>
        </section>
      </div>`;

    this.root.querySelector("#runtime-summary-form").addEventListener("submit", event => {
      event.preventDefault();
      this.runAction(() => this.startSummary());
    });
    this.root.querySelector("#runtime-grant-form").addEventListener("submit", event => {
      event.preventDefault();
      this.runAction(() => this.issueGrant());
    });
    this.root.querySelector("#runtime-trace-form").addEventListener("submit", event => {
      event.preventDefault();
      this.runAction(() => this.loadTraces());
    });
    document.getElementById("runtime-refresh")?.addEventListener("click", () => this.refresh());
    this.root.addEventListener("click", event => {
      const revoke = event.target.closest("[data-runtime-revoke]");
      if (!revoke) return;
      this.runAction(() => this.revokeGrant(revoke.dataset.runtimeRevoke));
    });
    window.addEventListener("pagehide", this.onPageHide = () => this.dispose());
    window.addEventListener("pageshow", this.onPageShow = () => {
      if (this.state.page === "runtime") this.setActive(true);
    });
  }

  async runAction(action) {
    if (this.busy) return;
    const generation = this.generation;
    this.busy = true;
    this.setButtonsDisabled(true);
    try { await action(); }
    catch (error) {
      if (generation === this.generation && this.active) {
        this.operationError = String(error?.message || error);
        this.renderFeedback();
      }
    } finally {
      if (generation === this.generation) {
        this.busy = false;
        this.setButtonsDisabled(false);
      }
    }
  }

  setButtonsDisabled(disabled) {
    if (!this.root) return;
    ["runtime-summary-submit", "runtime-grant-submit"].forEach(id => {
      const button = this.root.querySelector(`#${id}`);
      if (button) button.disabled = disabled || (id === "runtime-grant-submit" && !this.canIssueGrant());
    });
    this.root.querySelector("#runtime-trace-form button")?.toggleAttribute("disabled", disabled);
    document.getElementById("runtime-refresh")?.toggleAttribute("disabled", disabled);
  }

  canIssueGrant() {
    return Boolean(this.service?.available && this.service?.enabled && this.service?.registered);
  }

  setActive(active) {
    const next = Boolean(active);
    if (this.active === next) return;
    this.active = next;
    this.generation++;
    this.stopPolling();
    if (next) this.refresh();
    else {
      this.busy = false;
      this.setButtonsDisabled(false);
      this.clearToken();
    }
  }

  dispose() {
    this.active = false;
    this.generation++;
    this.stopPolling();
    this.clearToken();
  }

  stopPolling() {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
  }

  async read(path, params = {}) {
    const query = new URLSearchParams(params).toString();
    return this.api.unwrapResponse(await this.api.request(query ? `${path}?${query}` : path,
      { method: "GET", retries: 0 }));
  }

  async refresh() {
    if (!this.active || !this.root) return;
    const generation = this.generation;
    const sequence = ++this.refreshSequence;
    this.stopPolling();
    this.error = "";
    this.traceError = "";
    this.renderFeedback();
    try {
      const result = await this.read("runtime/status");
      if (!this.active || generation !== this.generation || sequence !== this.refreshSequence) return;
      this.jobs = asArray(result.summary_jobs);
      this.traces = asArray(result.recall_traces);
      this.service = result.service || {};
      this.grants = asArray(this.service.grants).map(grant => this.publicGrant(grant));
      this.renderAll();
      this.schedulePolling(generation);
    } catch (error) {
      if (!this.active || generation !== this.generation || sequence !== this.refreshSequence) return;
      this.error = String(error?.message || error);
      this.renderAll();
    }
  }

  schedulePolling(generation) {
    this.stopPolling();
    if (!this.active || generation !== this.generation || !this.jobs.some(job => activeStatuses.has(job.status))) return;
    this.timer = setTimeout(() => this.pollJobs(generation), 1600);
  }

  async pollJobs(generation) {
    if (!this.active || generation !== this.generation) return;
    const activeJobs = this.jobs.filter(job => activeStatuses.has(job.status) && job.operation_id);
    await Promise.all(activeJobs.map(async job => {
      try {
        const result = await this.read("runtime/summary/status", { operation_id: job.operation_id });
        if (this.active && generation === this.generation && result) {
          this.replaceJob(result);
          this.operationError = "";
        }
      } catch (error) {
        if (this.active && generation === this.generation) this.operationError = String(error?.message || error);
      }
    }));
    if (!this.active || generation !== this.generation) return;
    this.renderJobs();
    this.renderFeedback();
    this.schedulePolling(generation);
  }

  replaceJob(job) {
    const index = this.jobs.findIndex(current => current.operation_id === job.operation_id);
    if (index >= 0) this.jobs.splice(index, 1, job);
    else this.jobs.unshift(job);
  }

  async startSummary() {
    const generation = this.generation;
    const session = this.root.querySelector("#runtime-summary-session").value.trim();
    const countText = this.root.querySelector("#runtime-message-count").value.trim();
    if (!session) throw new Error(tr("runtime.sessionRequired"));
    const body = { session_id: session };
    if (countText) {
      const count = Number(countText);
      if (!Number.isSafeInteger(count) || count < 2 || count > 10000) throw new Error(tr("runtime.messageCountInvalid"));
      body.message_count = count;
    }
    this.operationError = "";
    const result = await this.api.post("runtime/summary", body);
    if (!this.active || generation !== this.generation) return;
    if (result?.operation_id) this.replaceJob(result);
    else this.operationError = result?.reason ? `${this.statusText(result.status)} · ${String(result.reason)}` : this.statusText(result?.status || "unknown");
    this.root.querySelector("#runtime-summary-session").value = "";
    this.renderJobs();
    this.renderFeedback();
    this.schedulePolling(this.generation);
  }

  async loadTraces() {
    const generation = this.generation;
    this.traceSession = this.root.querySelector("#runtime-trace-session").value.trim();
    const params = { limit: 100 };
    if (this.traceSession) params.session_id = this.traceSession;
    this.traceError = "";
    try {
      const traces = await this.read("runtime/traces", params);
      if (!this.active || generation !== this.generation) return;
      this.traces = asArray(traces);
      this.renderTraces();
    } catch (error) {
      if (!this.active || generation !== this.generation) return;
      this.traceError = String(error?.message || error);
      this.renderTraces();
      throw error;
    }
  }

  async issueGrant() {
    const generation = this.generation;
    if (!this.canIssueGrant()) throw new Error(tr("runtime.grantUnavailable"));
    const origin = this.root.querySelector("#runtime-origin").value.trim();
    const persona = this.root.querySelector("#runtime-persona").value.trim();
    const lifetime = Number(this.root.querySelector("#runtime-lifetime").value);
    if (origin.length < 3 || origin.length > 512 || /[*?\r\n]/.test(origin) || origin.split(":").length < 3) throw new Error(tr("runtime.originInvalid"));
    if (!persona || persona.length > 200 || persona === "[%None]") throw new Error(tr("runtime.personaRequired"));
    if (!Number.isSafeInteger(lifetime) || lifetime < 1 || lifetime > 365) throw new Error(tr("runtime.lifetimeInvalid"));
    const result = await this.api.post("runtime/grants", {
      origin, persona_id: persona,
      label: this.root.querySelector("#runtime-grant-label").value.trim(),
      lifetime_days: lifetime,
      background: this.root.querySelector("#runtime-background").checked,
    });
    if (!this.active || generation !== this.generation) {
      if (result?.id) {
        try { await this.api.post("runtime/grants/revoke", { grant_id: result.id }); } catch { /* inaccessible grant is still hidden */ }
      }
      return;
    }
    // Keep only public metadata in the list; the bearer token exists in this local variable
    // and the short-lived dialog until it is dismissed or the page is left.
    const grant = this.publicGrant(result);
    if (grant.id) this.grants = [grant, ...this.grants.filter(item => item.id !== grant.id)];
    this.showToken(result?.grant || "");
    this.renderGrants();
    this.root.querySelector("#runtime-grant-label").value = "";
  }

  async revokeGrant(id) {
    if (!id) return;
    const generation = this.generation;
    await this.api.post("runtime/grants/revoke", { grant_id: id });
    if (!this.active || generation !== this.generation) return;
    this.grants = this.grants.filter(grant => grant.id !== id);
    this.renderGrants();
  }

  publicGrant(grant) {
    if (!grant || typeof grant !== "object") return {};
    const { id, origin, persona_id, background, label, created_at, expires_at } = grant;
    return { id, origin, persona_id, background, label, created_at, expires_at };
  }

  showToken(token) {
    this.clearToken();
    if (!token) return;
    this.tokenValue = String(token);
    const dialog = document.createElement("dialog");
    dialog.className = "runtime-token-dialog";
    const title = document.createElement("h2");
    title.textContent = tr("runtime.tokenTitle");
    const note = document.createElement("p");
    note.textContent = tr("runtime.tokenHint");
    const value = document.createElement("code");
    value.className = "runtime-token-value";
    value.textContent = this.tokenValue;
    const actions = document.createElement("div");
    actions.className = "runtime-actions";
    const copy = document.createElement("button");
    copy.className = "btn btn-secondary btn-sm";
    copy.type = "button";
    copy.textContent = tr("runtime.copyToken");
    copy.addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(this.tokenValue); copy.textContent = tr("runtime.tokenCopied"); }
      catch { value.focus?.(); }
    });
    const dismiss = document.createElement("button");
    dismiss.className = "btn btn-primary btn-sm";
    dismiss.type = "button";
    dismiss.textContent = tr("common.close");
    dismiss.addEventListener("click", () => this.clearToken());
    actions.append(copy, dismiss);
    dialog.append(title, note, value, actions);
    dialog.addEventListener("cancel", event => { event.preventDefault(); this.clearToken(); });
    dialog.addEventListener("close", () => this.clearToken());
    document.body.appendChild(dialog);
    this.tokenDialog = dialog;
    dialog.showModal();
  }

  clearToken() {
    if (this.tokenDialog) {
      const dialog = this.tokenDialog;
      this.tokenDialog = null;
      dialog.removeEventListener("close", this.clearToken);
      try { if (dialog.open) dialog.close(); } catch { /* ignored */ }
      dialog.remove();
    }
    this.tokenValue = "";
  }

  renderAll() {
    this.renderService();
    this.renderJobs();
    this.renderGrants();
    this.renderTraces();
    this.renderFeedback();
  }

  renderService() {
    if (!this.root) return;
    const badge = this.root.querySelector("#runtime-service-badge");
    const message = this.root.querySelector("#runtime-service-message");
    if (!badge || !message) return;
    const available = Boolean(this.service?.available);
    const enabled = Boolean(this.service?.enabled);
    const registered = Boolean(this.service?.registered);
    badge.textContent = available && enabled && registered ? tr("runtime.serviceReady") : tr("runtime.serviceOff");
    badge.classList.toggle("is-ready", available && enabled && registered);
    const states = [
      `${tr("runtime.serviceAvailable")}: ${available ? tr("common.yes") : tr("common.no")}`,
      `${tr("runtime.serviceEnabled")}: ${enabled ? tr("common.yes") : tr("common.no")}`,
      `${tr("runtime.serviceRegistered")}: ${registered ? tr("common.yes") : tr("common.no")}`,
    ];
    message.textContent = states.join(" · ");
    const submit = this.root.querySelector("#runtime-grant-submit");
    if (submit) submit.disabled = this.busy || !this.canIssueGrant();
  }

  renderJobs() {
    const list = this.root?.querySelector("#runtime-job-list");
    if (!list) return;
    const jobs = this.jobs.slice().sort((a, b) => Number(b.created_at || b.started_at || 0) - Number(a.created_at || a.started_at || 0));
    if (!jobs.length) { list.innerHTML = `<p class="runtime-empty">${esc(tr("runtime.noJobs"))}</p>`; return; }
    list.innerHTML = jobs.map(job => {
      const total = Math.max(0, Number(job.total_windows) || 0);
      const completed = Math.max(0, Number(job.completed_windows) || 0);
      const progress = total ? Math.min(100, Math.round(completed / total * 100)) : 0;
      const active = activeStatuses.has(job.status);
      const statusLabel = this.statusText(job.status);
      const details = [job.stage && `${tr("runtime.stage")}: ${job.stage}`, job.session_id && `${tr("runtime.session")}: ${job.session_id}`].filter(Boolean).join(" · ");
      return `<article class="runtime-record">
        <div class="runtime-record-head"><strong>${esc(statusLabel)}</strong><span class="runtime-record-time">${esc(safeDate(job.created_at || job.started_at))}</span></div>
        <p class="runtime-record-meta">${esc(details || job.kind || "summary")}</p>
        ${total ? `<div class="runtime-progress-label"><span>${esc(tr("runtime.windowProgress", completed, total))}</span><span>${progress}%</span></div><progress max="${total}" value="${Math.min(total, completed)}" aria-label="${esc(tr("runtime.windowProgress", completed, total))}"></progress>` : active ? `<progress aria-label="${esc(tr("runtime.running"))}"></progress>` : ""}
        ${job.memory_ids?.length ? `<p class="runtime-record-meta">${esc(tr("runtime.createdMemories"))}: ${esc(job.memory_ids.join(", "))}</p>` : ""}
        ${job.error ? `<p class="runtime-error">${esc(job.error)}</p>` : ""}
        ${job.reason ? `<p class="runtime-record-meta">${esc(job.reason)}</p>` : ""}
      </article>`;
    }).join("");
  }

  statusText(status) {
    const map = { queued: "runtime.status.queued", running: "runtime.status.running", preparing: "runtime.status.running", summarizing: "runtime.status.running", storing: "runtime.status.running", completed: "runtime.status.completed", partial: "runtime.status.partial", failed: "runtime.status.failed", interrupted: "runtime.status.interrupted", cancelled: "runtime.status.cancelled", skipped: "runtime.status.skipped", busy: "runtime.status.busy" };
    return tr(map[status] || "runtime.status.unknown", String(status || ""));
  }

  renderGrants() {
    const list = this.root?.querySelector("#runtime-grant-list");
    if (!list) return;
    if (!this.grants.length) { list.innerHTML = `<p class="runtime-empty">${esc(tr("runtime.noGrants"))}</p>`; return; }
    list.innerHTML = this.grants.map(grant => `<article class="runtime-record runtime-grant-record">
      <div class="runtime-record-head"><strong>${esc(grant.label || tr("runtime.unnamedGrant"))}</strong><button type="button" class="btn btn-ghost btn-sm" data-runtime-revoke="${esc(grant.id || "")}">${esc(tr("runtime.revoke"))}</button></div>
      <p class="runtime-record-meta">${esc(grant.origin || "")} · ${esc(grant.persona_id || "")}</p>
      <p class="runtime-record-meta">${esc(tr("runtime.expires"))}: ${esc(safeDate(grant.expires_at))}${grant.background ? ` · ${esc(tr("runtime.background"))}` : ""}</p>
    </article>`).join("");
  }

  renderTraces() {
    const list = this.root?.querySelector("#runtime-trace-list");
    const feedback = this.root?.querySelector("#runtime-trace-feedback");
    if (!list || !feedback) return;
    feedback.textContent = this.traceError;
    feedback.classList.toggle("is-error", Boolean(this.traceError));
    if (!this.traces.length) { list.innerHTML = `<p class="runtime-empty">${esc(tr("runtime.noTraces"))}</p>`; return; }
    list.innerHTML = this.traces.map(trace => {
      const candidates = asArray(trace.candidates).map(item => `${item.id ?? item.memory_id ?? "?"}${Number.isFinite(Number(item.score)) ? ` (${Number(item.score).toFixed(3)})` : ""}`).join(", ");
      const injected = asArray(trace.injected_ids).join(", ") || tr("runtime.none");
      const followups = asArray(trace.followup_ids).join(", ") || tr("runtime.none");
      const strategyKey = { current_query: "runtime.strategy.current", image_caption: "runtime.strategy.image", followup_continuity: "runtime.strategy.followup" }[trace.strategy];
      const reason = trace.reason ? `${tr("runtime.reason")}: ${trace.reason}` : "";
      const diagnostic = [
        `${tr("runtime.candidates")}: ${candidates || tr("runtime.none")}`,
        `${tr("runtime.injected")}: ${injected}`,
        `${tr("runtime.followups")}: ${followups}`,
        `${tr("runtime.inputLength")}: ${Number(trace.input_query_chars) || 0} → ${Number(trace.query_chars) || 0}`,
        `${tr("runtime.elapsed")}: ${Number(trace.elapsed_ms) || 0} ms`,
        trace.injection_method && `${tr("runtime.injectionMethod")}: ${trace.injection_method}`,
      ].filter(Boolean).join(" · ");
      return `<article class="runtime-record runtime-trace-record">
        <div class="runtime-record-head"><strong>${esc(tr(strategyKey || "runtime.strategy.unknown"))}</strong><span class="runtime-state ${trace.status === "injected" || trace.status === "success" ? "is-ready" : ""}">${esc(String(trace.status || trace.reason || "—"))}</span></div>
        <p class="runtime-record-meta">${esc(trace.session_id || "")} · ${esc(safeDate(trace.timestamp))} · ${esc(tr("runtime.imageCaptions", Number(trace.image_caption_count) || 0))}</p>
        <p class="runtime-record-meta">${esc(diagnostic)}</p>
        ${reason ? `<p class="runtime-record-meta">${esc(reason)}</p>` : ""}
        ${trace.error_type ? `<p class="runtime-error">${esc(tr("runtime.errorType"))}: ${esc(trace.error_type)}</p>` : ""}
        ${trace.error ? `<p class="runtime-error">${esc(trace.error)}</p>` : ""}
      </article>`;
    }).join("");
  }

  renderFeedback() {
    const operation = this.root?.querySelector("#runtime-operation-feedback");
    if (!operation) return;
    operation.textContent = this.error || this.operationError;
    operation.classList.toggle("is-error", Boolean(this.error || this.operationError));
  }

  refreshLabels() {
    if (!this.root) return;
    // The host i18n pass updates generated data-i18n nodes; redraw data rows.
    this.renderService();
    this.renderJobs();
    this.renderGrants();
    this.renderTraces();
    this.renderFeedback();
    if (this.tokenDialog) {
      const title = this.tokenDialog.querySelector("h2");
      const note = this.tokenDialog.querySelector("p");
      if (title) title.textContent = tr("runtime.tokenTitle");
      if (note) note.textContent = tr("runtime.tokenHint");
      this.tokenDialog.querySelectorAll("button")[0]?.replaceChildren(document.createTextNode(tr("runtime.copyToken")));
      this.tokenDialog.querySelectorAll("button")[1]?.replaceChildren(document.createTextNode(tr("common.close")));
    }
  }
}
