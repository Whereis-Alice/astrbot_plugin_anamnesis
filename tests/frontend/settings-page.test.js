import test from "node:test";
import assert from "node:assert/strict";
import { SettingsPage } from "../../pages/dashboard/modules/settings-page.js";
const fields = [{ path: "user_profile.enabled", type: "bool", value: false }, { path: "retrieval.timeout", type: "float", value: 5, min: 0, max: 120 }, { path: "identity.sessions", type: "list", value: [] }];
function setup(api) {
  const elements = {};
  const el = () => ({ textContent: "", innerHTML: "", disabled: false, setAttribute() {}, addEventListener() {}, querySelectorAll: () => [], classList: { toggle() {} } });
  globalThis.window = { t: (k, ...args) => `${k}:${args.join("|")}`, getLanguage: () => "zh" };
  globalThis.document = { getElementById: id => elements[id] ||= el(), querySelectorAll: () => [] };
  const page = new SettingsPage({}, api); page.sections = [{ key: "profiles", title: "Profiles", fields: structuredClone(fields) }];
  return { page, elements };
}
function input(path, value, extra = {}) { return { value, dataset: { settingPath: path, ...extra.dataset }, checked: extra.checked, setAttribute() {}, closest: () => null }; }
test("settings preserve false, zero and structured types; only changed paths are posted", async () => {
  const posts = [], { page } = setup({ async post(path, body, options) { posts.push({ path, body, options }); return { config: {} }; } });
  page.change(input("user_profile.enabled", "", { checked: true }));
  page.change(input("retrieval.timeout", "0"));
  page.change(input("identity.sessions", '["chat:A"]', { dataset: { structured: "true" } }));
  await page.save();
  assert.deepEqual(posts, [{ path: "config/update", body: { updates: { "user_profile.enabled": true, "retrieval.timeout": 0, "identity.sessions": ["chat:A"] } }, options: { retries: 0 } }]);
  assert.equal(page.draft.size, 0);
});
test("invalid JSON and out-of-range numbers block a save; correcting restores the original", () => {
  const { page, elements } = setup({});
  page.change(input("identity.sessions", '{', { dataset: { structured: "true" } }));
  page.change(input("retrieval.timeout", "-1"));
  assert.equal(page.invalid.size, 2); assert.equal(elements["settings-save"].disabled, true);
  page.change(input("identity.sessions", '[]', { dataset: { structured: "true" } }));
  page.change(input("retrieval.timeout", "5"));
  assert.equal(page.invalid.size, 0); assert.equal(page.draft.size, 0);
});
test("a failed save retains the user's changes and displays an inline error", async () => {
  const { page, elements } = setup({ async post() { throw new Error("database busy <x>"); } });
  page.change(input("user_profile.enabled", "", { checked: true })); await page.save();
  assert.equal(page.draft.get("user_profile.enabled"), true);
  assert.match(elements["settings-feedback"].innerHTML, /database busy &lt;x&gt;/);
});

test("an older refresh cannot overwrite the configuration accepted by a later save", async () => {
  let finishFetch;
  const { page } = setup({
    get() { return new Promise(resolve => { finishFetch = resolve; }); },
    async post() { return { config: { user_profile: { enabled: true } } }; },
  });
  const refreshing = page.fetch();
  page.change(input("user_profile.enabled", "", { checked: true }));
  await page.save();
  finishFetch({ sections: [{ key: "profiles", fields: structuredClone(fields) }], config: { user_profile: { enabled: false } } });
  await refreshing;
  assert.equal(page.config.user_profile.enabled, true);
  assert.equal(page.fields().find(field => field.path === "user_profile.enabled").value, true);
});

test("refresh during a save cannot replace the disabled editor with old values", async () => {
  let finishSave;
  let reads = 0;
  const { page } = setup({
    async get() { reads++; return { sections: [], config: {} }; },
    post() { return new Promise(resolve => { finishSave = resolve; }); },
  });
  page.change(input("user_profile.enabled", "", { checked: true }));
  const saving = page.save();
  await page.fetch();
  assert.equal(reads, 0);
  finishSave({ config: { user_profile: { enabled: true } } });
  await saving;
  assert.equal(page.fields().length, fields.length);
});

test("global search includes hidden advanced options and category selection truly filters", () => {
  const { page, elements } = setup({});
  page.sections.push({ key: "advanced", fields: [
    { path: "advanced.strategy", value: "rrf", default: "rrf", options: ["rrf"], option_labels: ["加权融合"], common: false },
  ] });
  page.query = "加权融合";
  page.render();
  assert.match(elements["settings-sections"].innerHTML, /advanced.strategy/);
  page.query = "";
  page.mode = "advanced";
  page.category = "advanced";
  page.render();
  assert.doesNotMatch(elements["settings-sections"].innerHTML, /retrieval.timeout/);
  assert.match(elements["settings-sections"].innerHTML, /advanced.strategy/);
  page.category = "";
  page.render();
  assert.match(elements["settings-sections"].innerHTML, /retrieval.timeout/);
});

test("non-default view, reset and invalid fields preserve typed drafts", () => {
  const { page, elements } = setup({});
  const field = page.fields()[1];
  field.default = 0;
  page.mode = "modified";
  page.render();
  assert.match(elements["settings-sections"].innerHTML, /data-reset-path="retrieval.timeout"/);
  assert.doesNotMatch(elements["settings-sections"].innerHTML, /identity.sessions/);
  page.change(input(field.path, "-2"));
  assert.equal(elements["settings-problem"].hidden, false);
  page.setDraft(field, field.default);
  page.render();
  assert.equal(page.draft.get(field.path), 0);
  assert.equal(page.invalid.size, 0);
  assert.doesNotMatch(elements["settings-sections"].innerHTML, /retrieval.timeout/);
});

test("fallback changes require confirmation and retain order", async () => {
  const posts = [], { page } = setup({ async post(path, body) { posts.push(body); return {}; } });
  const path = "provider_settings.llm_fallback_provider_ids";
  page.sections[0].fields.push({ path, type: "list", value: [], default: [] });
  page.change(input(path, "a\na"));
  assert.equal(page.invalid.size, 1);
  page.change(input(path, " b\na"));
  let visible = false;
  page.peek = {
    open() { visible = true; },
    close() { visible = false; },
    showConfirmDialog: async () => { assert.equal(visible, true); return false; },
  };
  await page.save();
  assert.equal(posts.length, 0);
  assert.deepEqual(page.draft.get(path), ["b", "a"]);
  assert.equal(visible, false);
  page.peek.showConfirmDialog = async () => true;
  await page.save();
  assert.deepEqual(posts, [{ updates: { [path]: ["b", "a"] } }]);
});
