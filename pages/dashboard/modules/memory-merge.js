import { esc } from "./utils.js";

const ACTIVE = new Set(["queued", "rollback_queued", "rollback_running", "running", "writing", "archiving", "restoring"]);
const TERMINAL = new Set(["completed", "rolled_back", "failed", "cancelled", "stale", "interrupted", "rollback_failed"]);
const POLL_MS = 1200;
const MAX_FAILURES = 5;

const copy = {
  zh: {
    count: "请选择 2–20 条当前可用的记忆。", preview: "正在生成合并预览…",
    previewTitle: "合并预览", source: "来源记忆", merged: "合并结果",
    facts: "关键事实", topics: "主题", confirm: "确认并合并", dismiss: "放弃预览",
    running: "正在合并", queued: "等待合并", writing: "正在写入合并记忆", archiving: "正在归档来源记忆",
    completed: "合并完成", failed: "合并失败", stale: "来源已变化，无法继续",
    cancelled: "合并已取消", rolled_back: "合并已撤销", rollback_failed: "撤销失败，可重试",
    interrupted: "任务中断", restoring: "正在撤销合并", progress: "来源记忆：{0}/{1}",
    cancel: "取消任务", rollback: "撤销合并", retry: "重试查询", close: "关闭",
    previewFailed: "生成预览失败：{0}", executeFailed: "确认请求失败：{0}", statusFailed: "查询进度失败：{0}",
    cancelConfirm: "取消可能已进入提交阶段的合并任务？", rollbackConfirm: "撤销这次合并并恢复来源记忆？",
    expiry: "预览确认令牌只保存在当前页面内；离开页面或刷新后需重新生成预览。",
    expired: "预览已失效，请重新生成。", already: "已有合并任务正在进行。",
  },
  en: {
    count: "Select 2–20 active memories.", preview: "Generating merge preview…",
    previewTitle: "Merge preview", source: "Source memories", merged: "Merged result",
    facts: "Key facts", topics: "Topics", confirm: "Confirm and merge", dismiss: "Discard preview",
    running: "Merging", queued: "Queued", writing: "Writing merged memory", archiving: "Archiving source memories",
    completed: "Merge completed", failed: "Merge failed", stale: "Sources changed; merge cannot continue",
    cancelled: "Merge cancelled", rolled_back: "Merge undone", rollback_failed: "Undo failed; retry is available",
    interrupted: "Task interrupted", restoring: "Undoing merge", progress: "Source memories: {0}/{1}",
    cancel: "Cancel task", rollback: "Undo merge", retry: "Retry status", close: "Close",
    previewFailed: "Preview failed: {0}", executeFailed: "Confirmation request failed: {0}", statusFailed: "Progress request failed: {0}",
    cancelConfirm: "Cancel this merge task? It may already be committing.", rollbackConfirm: "Undo this merge and restore the source memories?",
    expiry: "The confirmation token stays in this page only. Recreate the preview after leaving or refreshing.",
    expired: "The preview expired. Generate a new preview.", already: "A merge task is already active.",
  },
  ru: {
    count: "Выберите 2–20 активных воспоминаний.", preview: "Создание предпросмотра объединения…",
    previewTitle: "Предпросмотр объединения", source: "Исходные воспоминания", merged: "Результат",
    facts: "Ключевые факты", topics: "Темы", confirm: "Подтвердить объединение", dismiss: "Отменить предпросмотр",
    running: "Объединение", queued: "В очереди", writing: "Запись объединённого воспоминания", archiving: "Архивация исходных воспоминаний",
    completed: "Объединение завершено", failed: "Ошибка объединения", stale: "Источники изменились; продолжение невозможно",
    cancelled: "Объединение отменено", rolled_back: "Объединение отменено с восстановлением", rollback_failed: "Ошибка отмены; можно повторить",
    interrupted: "Задача прервана", restoring: "Отмена объединения", progress: "Исходные воспоминания: {0}/{1}",
    cancel: "Отменить задачу", rollback: "Отменить объединение", retry: "Повторить запрос", close: "Закрыть",
    previewFailed: "Ошибка предпросмотра: {0}", executeFailed: "Ошибка подтверждения: {0}", statusFailed: "Ошибка получения статуса: {0}",
    cancelConfirm: "Отменить задачу объединения? Возможно, уже выполняется запись.", rollbackConfirm: "Отменить объединение и восстановить исходные воспоминания?",
    expiry: "Токен подтверждения хранится только на этой странице. После выхода или обновления создайте предпросмотр заново.",
    expired: "Срок предпросмотра истёк. Создайте его заново.", already: "Задача объединения уже выполняется.",
  },
};

function locale() {
  const value = window.getLanguage?.() || "zh";
  return copy[String(value).split("-")[0]] || copy.zh;
}
function text(key, ...args) {
  return (locale()[key] || key).replace(/\{(\d+)\}/g, (_, index) => String(args[index] ?? ""));
}
function contentOf(value) {
  return typeof value === "string" ? value : value?.content || value?.text || value?.summary || "";
}
function terminal(status) { return TERMINAL.has(status); }

/** Preview, execute, poll, cancel and rollback a selected-memory merge. */
export class MemoryMerge {
  constructor(api, { getSelection, clearSelection, onSettled, isBlocked } = {}) {
    this.api = api;
    this.getSelection = getSelection || (() => []);
    this.clearSelection = clearSelection || (() => {});
    this.onSettled = onSettled || (() => {});
    this.isBlocked = isBlocked || (() => false);
    this.container = null;
    this.busy = false;
    this.paused = false;
    this.generation = 0;
    this.failures = 0;
    this.executeStarted = false;
    this.preview = null;
    this.confirmationToken = null;
    this.operation = null;
    this.settledNotified = false;
  }

  init() {
    this.container = document.getElementById("mem-merge-progress");
    document.getElementById("mem-merge-btn")?.addEventListener("click", () => this.createPreview());
    this.container?.addEventListener("click", event => {
      const button = event.target.closest("[data-merge-action]");
      if (!button || button.disabled) return;
      const action = button.dataset.mergeAction;
      if (action === "execute") this.execute();
      else if (action === "dismiss") this.dismissPreview();
      else if (action === "cancel") this.cancel();
      else if (action === "rollback") this.rollback();
      else if (action === "retry") this.poll();
      else if (action === "close") this.close();
    });
    window.addEventListener?.("pagehide", () => this.pause(), { once: true });
    this.render();
  }

  updateSelection() {
    const button = document.getElementById("mem-merge-btn");
    if (!button) return;
    const ids = this.getSelection();
    const active = this.operation && ACTIVE.has(this.operation.status);
    button.disabled = this.busy || active || this.isBlocked() || ids.length < 2 || ids.length > 20;
    button.title = ids.length < 2 || ids.length > 20 ? text("count") : "";
  }

  async createPreview() {
    if (this.busy || this.operation && ACTIVE.has(this.operation.status)) return;
    const selected = this.getSelection();
    const ids = selected.map(item => typeof item === "object" ? Number(item.memory_id) : Number(item));
    if (ids.length < 2 || ids.length > 20 || ids.some(id => !Number.isSafeInteger(id) || id <= 0)) {
      this.showError(text("count")); return;
    }
    if (selected.some(item => typeof item === "object" && typeof item.status === "string" && item.status !== "active")) {
      this.showError(text("count")); return;
    }
    this.busy = true;
    this.previewError = "";
    this.previewLoading = true;
    this.preview = null;
    this.confirmationToken = null;
    this.executeStarted = false;
    this.settledNotified = false;
    this.render();
    try {
      const result = await this.api.post("merges/preview", { memory_ids: ids }, { retries: 0 });
      if (!result?.operation_id || result.status !== "preview" || !result.confirmation_token) {
        throw new Error(result?.error || "Invalid merge preview response");
      }
      this.preview = result;
      this.confirmationToken = result.confirmation_token;
      this.operation = { ...result, kind: "selected_merge", status: "preview" };
    } catch (error) {
      this.previewError = text("previewFailed", error.message || String(error));
    } finally {
      this.busy = false;
      this.previewLoading = false;
      this.render();
    }
  }

  async execute() {
    if (this.busy || !this.preview || !this.confirmationToken || this.executeStarted) return;
    this.busy = true;
    this.executeStarted = true;
    const operationId = this.preview.operation_id;
    const token = this.confirmationToken;
    this.confirmationToken = null; // Never persist or reuse after the one write attempt.
    this.previewError = "";
    this.operation = { ...this.operation, status: "queued", phase: "queued" };
    this.render();
    try {
      const result = await this.api.post("merges/execute", {
        operation_id: operationId, confirmation_token: token,
      }, { retries: 0 });
      this.acceptStatus(result);
      this.clearSelection();
      this.onSettled({ refresh: false, status: this.operation });
      this.schedulePoll(0);
    } catch (error) {
      // Execution may have committed even if its response was lost. Query status;
      // never issue a second execution POST for this operation.
      this.executeError = text("executeFailed", error.message || String(error));
      this.schedulePoll(0);
    } finally {
      this.busy = false;
      this.render();
    }
  }

  acceptStatus(value) {
    if (!value || value.operation_id !== this.operation?.operation_id || typeof value.status !== "string") {
      throw new Error("Invalid merge status response");
    }
    this.operation = { ...this.operation, ...value };
    this.failures = 0;
    if (terminal(this.operation.status)) {
      this.clearTimer();
      this.confirmationToken = null;
      this.preview = null;
      if (["completed", "rolled_back"].includes(this.operation.status)) this.clearSelection();
      if (!this.settledNotified) {
        this.settledNotified = true;
        this.onSettled({ refresh: ["completed", "rolled_back"].includes(this.operation.status), status: this.operation });
      }
    }
    this.render();
  }

  async poll() {
    if (!this.operation?.operation_id || this.polling || this.paused) return;
    this.clearTimer();
    this.polling = true;
    this.pollError = "";
    this.render();
    try {
      const status = await this.api.get("merges/status", { operation_id: this.operation.operation_id });
      this.acceptStatus(status);
    } catch (error) {
      this.pollError = text("statusFailed", error.message || String(error));
      this.failures++;
    } finally {
      this.polling = false;
      this.render();
    }
    if (this.operation && ACTIVE.has(this.operation.status) && !this.paused) {
      if (this.failures < MAX_FAILURES) this.schedulePoll(POLL_MS * Math.min(this.failures + 1, 4));
    }
  }

  schedulePoll(delay = POLL_MS) {
    this.clearTimer();
    if (this.paused || !this.operation?.operation_id) return;
    this.timer = setTimeout(() => this.poll(), delay);
  }
  clearTimer() { clearTimeout(this.timer); this.timer = null; }
  pause() { this.paused = true; this.clearTimer(); }
  resume() {
    this.paused = false;
    if (this.operation && ACTIVE.has(this.operation.status)) this.schedulePoll(0);
    this.render();
  }

  async cancel() {
    if (this.busy || !this.operation?.operation_id || this.operation.can_cancel === false || terminal(this.operation.status)) return;
    if (!await this.confirm(text("cancel"), text("cancelConfirm"))) return;
    this.busy = true; this.render();
    try {
      const result = await this.api.post("merges/cancel", { operation_id: this.operation.operation_id }, { retries: 0 });
      this.acceptStatus(result);
    } catch (error) {
      this.actionError = error.message || String(error);
      this.schedulePoll(0);
    } finally { this.busy = false; this.render(); }
  }

  async rollback() {
    if (this.busy || !this.operation?.operation_id || !this.operation.can_rollback) return;
    if (!await this.confirm(text("rollback"), text("rollbackConfirm"))) return;
    this.busy = true; this.render();
    try {
      const result = await this.api.post("merges/rollback", { operation_id: this.operation.operation_id }, { retries: 0 });
      this.operation = { ...this.operation, ...result, status: result.status || "queued" };
      this.schedulePoll(0);
      this.onSettled({ refresh: false, status: this.operation });
    } catch (error) {
      this.actionError = error.message || String(error);
    } finally { this.busy = false; this.render(); }
  }

  confirm(title, message) {
    return new Promise(resolve => {
      const dialog = document.createElement("dialog");
      dialog.className = "admin-confirm-dialog";
      dialog.innerHTML = `<h2>${esc(title)}</h2><p class="admin-prose">${esc(message)}</p><div class="admin-actions"><button type="button" class="btn btn-secondary" data-result="false">${esc(text("close"))}</button><button type="button" class="btn btn-primary" data-result="true">${esc(title)}</button></div>`;
      document.body.appendChild(dialog);
      let finished = false;
      const finish = result => { if (finished) return; finished = true; dialog.close(); dialog.remove(); resolve(result); };
      dialog.querySelector('[data-result="false"]').addEventListener("click", () => finish(false));
      dialog.querySelector('[data-result="true"]').addEventListener("click", () => finish(true));
      dialog.addEventListener("cancel", event => { event.preventDefault(); finish(false); });
      dialog.addEventListener("close", () => finish(false));
      dialog.showModal();
    });
  }

  dismissPreview() {
    if (this.operation && this.operation.status === "preview") {
      this.preview = this.confirmationToken = null;
      this.operation = null;
      this.executeStarted = false;
      this.settledNotified = false;
    }
    this.render();
  }
  showError(message) { this.previewError = message; this.render(); }
  close() {
    this.clearTimer();
    this.preview = this.confirmationToken = null;
    this.operation = null;
    this.executeStarted = false;
    this.settledNotified = false;
    this.pollError = this.actionError = this.executeError = "";
    this.render();
  }

  render() {
    this.updateSelection();
    if (!this.container) this.container = document.getElementById("mem-merge-progress");
    if (!this.container) return;
    const op = this.operation;
    this.container.hidden = !this.previewLoading && !this.preview && !op && !this.previewError;
    const errors = [this.previewError, this.executeError, this.pollError, this.actionError].filter(Boolean);
    const body = [];
    if (this.previewLoading) body.push(`<p role="status">${esc(text("preview"))}</p>`);
    if (this.preview) {
      const old = Array.isArray(this.preview.old_contents) ? this.preview.old_contents : [];
      body.push(`<h3>${esc(text("previewTitle"))}</h3><div class="admin-compare"><div><h4>${esc(text("source"))}</h4>${old.map(item => `<article><strong>#${esc(item.memory_id ?? item.id ?? "")}</strong><pre class="admin-prose">${esc(contentOf(item))}</pre></article>`).join("")}</div><div><h4>${esc(text("merged"))}</h4><pre class="admin-prose">${esc(this.preview.new_content || "")}</pre>${this.preview.key_facts?.length ? `<h4>${esc(text("facts"))}</h4><ul>${this.preview.key_facts.map(item => `<li>${esc(item)}</li>`).join("")}</ul>` : ""}${this.preview.topics?.length ? `<h4>${esc(text("topics"))}</h4><p>${esc(this.preview.topics.join(" · "))}</p>` : ""}</div></div><p>${esc(text("expiry"))}</p><div class="admin-actions"><button class="btn btn-primary btn-sm" data-merge-action="execute" ${this.busy || !this.confirmationToken ? "disabled" : ""}>${esc(text("confirm"))}</button><button class="btn btn-secondary btn-sm" data-merge-action="dismiss" ${this.busy ? "disabled" : ""}>${esc(text("dismiss"))}</button></div>`);
    }
    if (op && op.status !== "preview") {
      const total = Math.max(0, Number(op.total) || 0);
      const completed = Math.max(0, Math.min(total || Infinity, Number(op.completed) || 0));
      const active = ACTIVE.has(op.status);
      const label = text(op.phase || op.status);
      body.push(`<h3>${esc(op.status === "completed" ? text("completed") : label)}</h3><p role="status">${esc(text("progress", completed, total))}${op.result?.error || op.error ? ` · ${esc(op.result?.error || op.error)}` : ""}</p><progress max="${total || 1}" value="${completed}" ${active ? "" : "hidden"}></progress>${op.result?.new_memory_id ? `<p>#${esc(op.result.new_memory_id)}</p>` : ""}<div class="admin-actions">${active && op.can_cancel !== false ? `<button class="btn btn-secondary btn-sm" data-merge-action="cancel" ${this.busy ? "disabled" : ""}>${esc(text("cancel"))}</button>` : ""}${op.can_rollback ? `<button class="btn btn-secondary btn-sm" data-merge-action="rollback" ${this.busy ? "disabled" : ""}>${esc(text("rollback"))}</button>` : ""}${this.pollError ? `<button class="btn btn-secondary btn-sm" data-merge-action="retry" ${this.polling ? "disabled" : ""}>${esc(text("retry"))}</button>` : ""}${!active ? `<button class="btn btn-ghost btn-sm" data-merge-action="close">${esc(text("close"))}</button>` : ""}</div>`);
    }
    if (errors.length) body.push(`<p role="alert" class="admin-prose">${errors.map(esc).join("<br>")}</p>`);
    this.container.innerHTML = body.join("");
    if (op && ACTIVE.has(op.status) && !this.paused && !this.timer && !this.polling) this.schedulePoll();
  }
}
