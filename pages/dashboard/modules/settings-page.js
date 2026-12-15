/** Schema-backed settings editor. Only changed paths are sent to the host. */
import { debounce, esc } from "./utils.js";
const COMMON = /(?:^|\.)(?:enabled|search_timeout_seconds|recall_timeout|recall_timeout_seconds|scope|scope_mode|granularity|provider_id|provider|maintenance_interval_hours|busy_timeout_ms)$|retrieval.*timeout|identity|user_profile\.enabled/;
const stable = value => Array.isArray(value) ? `[${value.map(stable).join(",")}]` : value && typeof value === "object" ? `{${Object.keys(value).sort().map(key => `${JSON.stringify(key)}:${stable(value[key])}`).join(",")}}` : JSON.stringify(value);
const same = (a, b) => stable(a) === stable(b);
const atPath = (obj, path) => path.split(".").reduce((value, key) => value?.[key], obj);

const PACE = ["reflection_engine.summary_trigger_rounds", "recall_engine.top_k"];
const PRESETS = [[20, 3], [10, 5], [5, 8]];
const FALLBACK = "provider_settings.llm_fallback_provider_ids";

export class SettingsPage {
  constructor(state, api, peek) {
    this.peek = peek;
    this.state = state; this.api = api; this.sections = []; this.config = {};
    this.draft = new Map(); this.invalid = new Map(); this.rawInvalid = new Map(); this.query = ""; this.mode = "common"; this.category = ""; this.collapsed = new Set();
    this._generation = 0;
  }
  t(key, ...args) { return window.t?.(key, ...args) || key; }
  text(zh, en, ru) {
    const language = String(window.getLanguage?.() || "zh").toLowerCase();
    return language.startsWith("ru") ? ru : language.startsWith("en") ? en : zh;
  }
  ensureControls() {
    const visible = this.sections.filter(section => (section.fields || []).some(field => this.matches(field)));
    if (!visible.some(section => section.key === this.category)) this.category = "";
    const category = document.getElementById("settings-category");
    if (category) {
      category.innerHTML = `<option value="">${esc(this.t("settings.allCategories"))}</option>` +
        visible.map(section => `<option value="${esc(section.key)}">${esc(section.title || section.key)}</option>`).join("");
      category.value = this.category;
    }
  }
  isCommon(field) { return field.common ?? COMMON.test(field.path); }
  isModified(field) { return field.default !== undefined && !same(this.value(field), field.default); }
  matches(field) {
    if (this.query) {
      const labels = Object.values(field.option_labels || {});
      return [field.path, field.label, field.hint, ...labels].join(" ").toLocaleLowerCase().includes(this.query.toLocaleLowerCase());
    }
    if (this.mode === "modified") return this.isModified(field) || this.invalid.has(field.path);
    return this.mode === "advanced" || this.isCommon(field);
  }
  async fetch() {
    if (this.saving) return;
    const generation = ++this._generation;
    this.feedback(this.t("common.loading"));
    try {
      const data = await this.api.get("config", { lang: window.getLanguage?.() || "zh" });
      if (generation !== this._generation) return;
      this.sections = Array.isArray(data.sections) ? data.sections : [];
      this.config = data.config || {};
      this.feedback(""); this.render();
    } catch (error) { if (generation === this._generation) this.feedback(error.message || this.t("settings.fetchFailed"), true, true); }
  }
  fields() { return this.sections.flatMap(section => section.fields || []); }
  value(field) {
    if (this.draft.has(field.path)) return this.draft.get(field.path);
    if (field.value !== undefined) return field.value;
    const configured = atPath(this.config, field.path);
    return configured !== undefined ? configured : field.default;
  }
  feedback(message, error = false, retry = false) {
    const el = document.getElementById("settings-feedback");
    if (!el) return;
    el.classList.toggle("hidden", !message); el.setAttribute("role", error ? "alert" : "status");
    el.innerHTML = esc(message) + (retry ? `<button class="btn btn-sm" id="settings-retry">${esc(this.t("common.retry"))}</button>` : "");
    document.getElementById("settings-retry")?.addEventListener("click", () => this.fetch());
  }
  control(field) {
    const value = this.value(field), path = esc(field.path);
    const textValue = this.rawInvalid.has(field.path) ? this.rawInvalid.get(field.path) : value;
    const attributes = `id="setting-${path}" data-setting-path="${path}"${this.saving ? " disabled" : ""} aria-describedby="hint-${path}"`;
    if (Array.isArray(field.options) && field.options.length) return `<select class="select input" ${attributes}>${field.options.map((option, index) => `<option value="${index}"${same(option, value) ? " selected" : ""}>${esc(Array.isArray(field.option_labels) ? field.option_labels[index] ?? option : field.option_labels?.[String(option)] ?? option)}</option>`).join("")}</select>`;
    if (field.type === "bool" || field.type === "boolean") return `<input class="settings-toggle" type="checkbox" ${attributes}${value ? " checked" : ""}>`;
    if (["int", "integer", "float", "number"].includes(field.type)) return `<input class="input" type="number" ${attributes} value="${esc(textValue ?? "")}" step="${esc(field.step ?? (["int", "integer"].includes(field.type) ? 1 : "any"))}"${field.min != null ? ` min="${esc(field.min)}"` : ""}${field.max != null ? ` max="${esc(field.max)}"` : ""}>`;
    if (field.path === FALLBACK) {
      const text = this.rawInvalid.get(field.path) ?? value.join("\n");
      const placeholder = this.text("每行一个模型 ID，最多 3 个", "One model ID per line, up to 3", "До трёх ID, по одному в строке");
      return `<textarea class="input textarea" rows="3" ${attributes} placeholder="${placeholder}">${esc(text)}</textarea>`;
    }
    const structured = ["list", "array", "object", "dict", "template_list"].includes(field.type) || Array.isArray(value) || (value && typeof value === "object");
    if (structured || field.type === "text" || String(value ?? "").length > 120) return `<textarea class="input textarea" rows="${structured ? 4 : 3}" ${attributes} data-structured="${Boolean(structured)}">${esc(this.rawInvalid.has(field.path) ? textValue : structured ? JSON.stringify(value ?? [], null, 2) : value ?? "")}</textarea>`;
    if (/secret|password/i.test(field.type || "")) return `<input class="input" type="password" autocomplete="new-password" ${attributes} value="" placeholder="${esc(this.t("settings.secretUnchanged"))}">`;
    if (field.suggestions?.length) {
      const options = field.suggestions.map(id => `<option value="${esc(id)}"></option>`).join("");
      return `<input class="input" type="text" ${attributes} list="choices-${path}" value="${esc(value ?? "")}"><datalist id="choices-${path}">${options}</datalist>`;
    }
    return `<input class="input" type="text" ${attributes} value="${esc(value ?? "")}">`;
  }
  defaultRow(field) {
    if (field.default === undefined) return "";
    let value = field.default;
    if (field.options) value = field.option_labels?.[field.options.indexOf(value)] ?? value;
    if (typeof value === "boolean") value = value ? this.text("开", "On", "Вкл.") : this.text("关", "Off", "Выкл.");
    if (typeof value === "object") value = JSON.stringify(value);
    if (value === "") value = this.text("空", "Empty", "Пусто");
    return `<div class="settings-default"><span>${this.text("默认", "Default", "По умолчанию")} · ${esc(value)}</span>
      <button type="button" class="btn btn-ghost btn-sm" data-reset-path="${esc(field.path)}"
        ${this.saving || !(this.isModified(field) || this.invalid.has(field.path)) ? "disabled" : ""}>
        ${this.text("恢复默认", "Reset", "Сбросить")}</button></div>`;
  }
  paceControls() {
    if (this.query || this.category || this.mode !== "common" || !PACE.every(path => this.fields().some(f => f.path === path))) return "";
    const names = [this.text("轻量", "Light", "Лёгкий"), this.text("均衡", "Balanced", "Баланс"), this.text("详细", "Detailed", "Подробный")];
    return `<div class="settings-presets">${PRESETS.map(([rounds, k], i) =>
      `<button type="button" data-preset="${i}" ${this.saving ? "disabled" : ""}><strong>${names[i]}</strong>
      <span>${this.text(`每 ${rounds} 轮总结 · 召回 ${k} 条`, `Summarize every ${rounds} turns · Recall ${k}`, `Итог через ${rounds} раундов · Выборка ${k}`)}</span></button>`
    ).join("")}</div>`;
  }
  setDraft(field, value) {
    this.invalid.delete(field.path);
    this.rawInvalid.delete(field.path);
    const original = field.value !== undefined ? field.value : atPath(this.config, field.path) ?? field.default;
    if (same(value, original)) this.draft.delete(field.path);
    else this.draft.set(field.path, value);
  }
  render() {
    this.ensureControls();
    const container = document.getElementById("settings-sections");
    if (!container) return;
    const q = this.query.toLocaleLowerCase();
    let count = 0;
    const html = this.sections.map(section => {
      if (this.category && this.category !== section.key) return "";
      const fields = (section.fields || []).filter(field => this.matches(field));
      if (!fields.length) return ""; count += fields.length;
      const opened = q || (this.category ? this.category === section.key : !this.collapsed.has(section.key));
      return `<details class="settings-section" id="settings-section-${esc(section.key)}" data-settings-section="${esc(section.key)}"${opened ? " open" : ""}><summary><span>${esc(section.title || section.key)}</span><span class="text-secondary">${fields.length}</span></summary>${section.hint ? `<p class="settings-section-hint">${esc(section.hint)}</p>` : ""}<div class="settings-fields">${fields.map(field => {
        const description = field.hint ? `<details class="settings-field-description"><summary>${this.text("详细说明", "Details", "Подробнее")}</summary><p id="hint-${esc(field.path)}">${esc(field.hint)}</p></details>` : "";
        return `<div class="settings-field${this.draft.has(field.path) ? " is-dirty" : ""}"><div class="settings-field-copy"><label for="setting-${esc(field.path)}">${esc(field.label || field.path)}</label>${description}<details class="settings-field-key"><summary>${esc(this.t("settings.configKey"))}</summary><code>${esc(field.path)}</code></details></div><div class="settings-field-control">${this.control(field)}${this.defaultRow(field)}<span class="settings-field-error" data-setting-error="${esc(field.path)}" role="alert">${esc(this.invalid.get(field.path) || "")}</span></div></div>`;
      }).join("")}</div></details>`;
    }).join("") || `<div class="table-empty">${esc(this.t("settings.noMatch"))}</div>`;
    const search = this.query ? `<div class="settings-search-summary">${this.text("全部设置中匹配", "Matches across settings", "Найдено во всех настройках")} · ${count}</div>` : "";
    container.innerHTML = search + this.paceControls() + html;
    this.updateDirty(); window.lmHydrateIcons?.();
    container.querySelectorAll("[data-settings-section]").forEach(el => el.addEventListener("toggle", () => { if (el.open) this.collapsed.delete(el.dataset.settingsSection); else this.collapsed.add(el.dataset.settingsSection); }));
  }
  updateDirty() {
    const save = document.getElementById("settings-save");
    if (save) save.disabled = this.saving || !this.draft.size || this.invalid.size > 0;
    const refresh = document.getElementById("settings-refresh");
    if (refresh) refresh.disabled = Boolean(this.saving);
    const dirty = document.getElementById("settings-dirty");
    if (dirty) dirty.textContent = this.draft.size ? this.t("settings.dirty", this.draft.size) : "";
    const problem = document.getElementById("settings-problem");
    if (problem) {
      problem.hidden = !this.invalid.size;
      problem.textContent = this.text("检查输入", "Check input", "Проверить ввод") + " · " + this.invalid.size;
    }
    const fields = new Map(this.fields().map(field => [field.path, field]));
    document.querySelectorAll("[data-preset]").forEach(button => {
      const match = PACE.every((path, i) => fields.has(path) && !this.invalid.has(path) && this.value(fields.get(path)) === PRESETS[button.dataset.preset][i]);
      button.setAttribute("aria-pressed", String(match));
    });
    const tabs = document.getElementById("settings-tabs");
    tabs?.querySelectorAll?.("[data-settings-tab]").forEach(button => {
      button.setAttribute("aria-selected", String(!this.query && button.dataset.settingsTab === this.mode));
      button.classList.toggle("is-active", !this.query && button.dataset.settingsTab === this.mode);
    });
  }
  change(input) {
    const field = this.fields().find(f => f.path === input.dataset.settingPath);
    if (!field) return;
    try {
      let value = input.value;
      if (Array.isArray(field.options) && field.options.length) value = field.options[Number(input.value)];
      else if (["bool", "boolean"].includes(field.type)) value = input.checked;
      else if (["int", "integer", "float", "number"].includes(field.type)) {
        value = Number(input.value);
        if (!input.value.trim() || !Number.isFinite(value) || (["int", "integer"].includes(field.type) && !Number.isInteger(value)) || (field.min != null && value < field.min) || (field.max != null && value > field.max)) throw new Error(this.t("settings.invalidNumber"));
      } else if (field.path === FALLBACK) {
        value = input.value.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
        if (value.length > 3 || new Set(value).size !== value.length)
          throw new Error(this.text("最多填写 3 个不同的模型 ID", "Enter up to 3 distinct IDs", "Укажите до трёх разных ID"));
      } else if (input.dataset.structured === "true") {
        value = JSON.parse(input.value);
        if ((["list", "array", "template_list"].includes(field.type) || Array.isArray(field.value)) && !Array.isArray(value)) throw new Error(this.t("settings.invalidArray"));
        if (["object", "dict"].includes(field.type) && (!value || Array.isArray(value) || typeof value !== "object")) throw new Error(this.t("settings.invalidJson"));
      }
      this.setDraft(field, value);
    } catch (error) { this.invalid.set(field.path, error instanceof SyntaxError ? this.t("settings.invalidJson") : error.message); this.rawInvalid.set(field.path, input.value); }
    const errorEl = [...document.querySelectorAll("[data-setting-error]")].find(el => el.dataset.settingError === field.path);
    if (errorEl) errorEl.textContent = this.invalid.get(field.path) || "";
    input.setAttribute("aria-invalid", this.invalid.has(field.path) ? "true" : "false");
    const reset = input.closest(".settings-field")?.querySelector?.("[data-reset-path]");
    if (reset) reset.disabled = !(this.isModified(field) || this.invalid.has(field.path));
    input.closest(".settings-field")?.classList.toggle("is-dirty", this.draft.has(field.path)); this.updateDirty();
  }
  async save() {
    if (this.saving || !this.draft.size || this.invalid.size) return;
    ++this._generation; // A refresh started before this write is now stale.
    this.saving = true; const updates = Object.fromEntries(this.draft); this.render();
    try {
      const risks = [];
      if (updates["memory_consolidation.keep_original"] === "delete")
        risks.push(this.text("整合后将直接删除旧记忆。", "Consolidation will delete originals.", "После объединения исходные записи будут удалены."));
      if (updates["forgetting_agent.auto_cleanup_enabled"])
        risks.push(this.text("将自动清理满足条件的记忆。", "Matching memories will be cleaned up automatically.", "Подходящие записи будут автоматически удаляться."));
      if (updates["graph_memory.enabled"] === false)
        risks.push(this.text("将停止图谱记忆功能。", "Graph memory will be disabled.", "Память графа будет отключена."));
      if (updates[FALLBACK]?.length)
        risks.push(this.text("主模型失败时，备用模型会收到相同的对话内容。", "Fallback models will receive the same conversation on failure.", "При сбое резервные модели получат ту же беседу."));
      if (risks.length) {
        this.peek.open(true);
        try {
          const confirmation = this.peek.showConfirmDialog(
            this.text("确认设置变更", "Confirm changes", "Подтвердите изменения"), risks.join(" "),
            { destructive: updates["memory_consolidation.keep_original"] === "delete" || !!updates["forgetting_agent.auto_cleanup_enabled"] },
          );
          document.getElementById("confirm-cancel-btn")?.focus?.();
          if (!await confirmation) return;
        } finally {
          this.peek.close();
        }
      }
      const data = await this.api.post("config/update", { updates }, { retries: 0 });
      this.config = data.config || this.config;
      this.fields().forEach(field => {
        const saved = atPath(this.config, field.path);
        if (saved !== undefined) field.value = saved;
        else if (Object.hasOwn(updates, field.path)) field.value = updates[field.path];
      });
      this.draft.clear(); this.feedback(this.t("settings.savedReload"));
    } catch (error) { this.feedback(error.message || this.t("settings.saveFailed"), true); }
    finally { this.saving = false; this.render(); }
  }
  initEventListeners() {
    if (this._bound) return; this._bound = true;
    this.ensureControls();
    document.getElementById("settings-refresh")?.addEventListener("click", () => this.fetch());
    document.getElementById("settings-save")?.addEventListener("click", () => this.save());
    const search = document.getElementById("settings-search");
    search?.addEventListener("input", debounce(() => {
      this.query = search.value.trim();
      this.category = "";
      this.render();
    }, 150));
    document.getElementById("settings-problem")?.addEventListener("click", () => {
      const path = this.invalid.keys().next().value;
      if (!path) return;
      search.value = this.query = path;
      this.category = "";
      this.render();
      document.getElementById("setting-" + path)?.focus();
    });
    document.getElementById("settings-sections")?.addEventListener("click", event => {
      if (this.saving) return;
      const reset = event.target.closest?.("[data-reset-path]");
      const preset = event.target.closest?.("[data-preset]");
      if (reset) {
        const field = this.fields().find(f => f.path === reset.dataset.resetPath);
        this.setDraft(field, field.default);
      } else if (preset) {
        const values = PRESETS[preset.dataset.preset];
        PACE.forEach((path, i) => this.setDraft(this.fields().find(f => f.path === path), values[i]));
      } else return;
      this.render();
    });
    document.getElementById("settings-tabs")?.addEventListener("click", event => {
      const button = event.target.closest?.("[data-settings-tab]");
      if (!button) return;
      search.value = this.query = "";
      this.mode = button.dataset.settingsTab;
      // Keep "All categories" available, but avoid opening hundreds of inputs at once.
      this.category = this.mode === "advanced" ? this.sections.find(s => s.fields?.length)?.key || "" : "";
      this.render();
    });
    document.getElementById("settings-category")?.addEventListener("change", event => {
      this.category = event.target.value;
      this.collapsed.clear();
      this.render();
    });
    document.getElementById("settings-sections")?.addEventListener("input", event => { if (event.target.dataset.settingPath) this.change(event.target); });
    document.getElementById("settings-sections")?.addEventListener("change", event => { if (event.target.dataset.settingPath) this.change(event.target); });
  }
}
