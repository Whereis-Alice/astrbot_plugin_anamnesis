import assert from "node:assert/strict";
import test from "node:test";
import { AdministrationPage, parseMemoryIds } from "../../pages/dashboard/modules/administration-page.js";

function setup(api = {}) {
  const elements = {};
  globalThis.window = { getLanguage: () => "zh" };
  globalThis.document = { getElementById: id => elements[id] ||= { innerHTML: "", textContent: "", value: "", hidden: false, files: [], listeners: {},
    addEventListener(type, listener) { this.listeners[type] = listener; }, scrollIntoView() {} } };
  const peek = { async showConfirmDialog() { return false; } };
  const page = new AdministrationPage({ page: "administration" }, api, peek);
  page.confirm = async (...args) => peek.showConfirmDialog(...args);
  return { page, elements, peek };
}

test("memory ID parser rejects missing, non-integer and unsafe values", () => {
  setup(); assert.deepEqual(parseMemoryIds("1, 2，1"), [1, 2]);
  for (const input of ["", "true", "-1", "1.2", "9007199254740992"]) assert.throws(() => parseMemoryIds(input));
});
test("operation and episode content is escaped", () => {
  const { page, elements } = setup();
  page.records = [{ id: '<script>alert(1)</script>', kind: '<img src=x>', status: "completed", created_at: 1 }];
  page.episodes = [{ id: "e", title: '<script>alert(2)</script>', summary: "<img src=x>", memory_ids: [1], source_session_id: "a<b" }];
  page.render();
  assert.ok(!elements["admin-records"].innerHTML.includes("<script>"));
  assert.ok(!elements["admin-episodes"].innerHTML.includes("<img"));
  assert.match(elements["admin-episodes"].innerHTML, /&lt;script/);
});
test("cancelled human confirmation never obtains or executes a token", async () => {
  const posts = []; const { page, elements } = setup({ async post(path, body) { posts.push({ path, body }); } });
  await page.showPreview({ operation_id: "p", old_content: "before", new_content: "after" });
  await elements["admin-execute-plan"].listeners.click();
  assert.deepEqual(posts, []); assert.equal(elements["admin-detail"].hidden, false);
});
test("human confirmation precedes token issue and execution", async () => {
  const posts = []; const { page, elements, peek } = setup({ async post(path, body) { posts.push({ path, body }); return { operation_id: "p", confirmation_token: "server-token" }; } });
  peek.showConfirmDialog = async () => true; page.fetch = async () => {};
  await page.showPreview({ operation_id: "p", old_content: "before", new_content: "after" });
  await elements["admin-execute-plan"].listeners.click();
  assert.deepEqual(posts.map(post => post.path), ["corrections/confirm", "corrections/execute"]);
  assert.equal(posts[1].body.confirmation_token, "server-token");
});
test("failed request shows feedback and releases action lock", async () => {
  const { page, elements } = setup();
  await page.run(async () => { throw Error("version changed"); });
  assert.equal(page.busy, false); assert.equal(elements["admin-feedback"].textContent, "version changed");
});

test("expired completed correction exposes cleanup without rollback", () => {
  const { page, elements } = setup();
  page.records = [{ id: "expired", kind: "correction", status: "completed", expired: true, created_at: 1 }];
  page.render();
  assert.match(elements["admin-records"].innerHTML, /data-admin-action="remove"/);
  assert.doesNotMatch(elements["admin-records"].innerHTML, /data-admin-action="rollback"/);
});
test("only terminal permanent deletion records can be removed and clear their tracked progress", async () => {
  const posts = [];
  const { page, elements } = setup({ async post(path, body) { posts.push({ path, body }); } });
  let reset = false;
  page.deletion = { operationId: "done", reset() { reset = true; } };
  page.fetch = async () => {};
  page.records = [
    { id: "running", kind: "permanent_delete", status: "running", created_at: 1 },
    { id: "done", kind: "permanent_delete", status: "completed", created_at: 1 },
  ];
  page.render();
  const html = elements["admin-records"].innerHTML;
  assert.match(html, /data-admin-action="remove" data-operation-id="done"/);
  assert.doesNotMatch(html, /data-admin-action="(?:restore|purge)"|data-admin-action="remove" data-operation-id="running"/);
  await page.action("remove", "done");
  assert.deepEqual(posts, [{ path: "operations/remove", body: { operation_id: "done" } }]);
  assert.equal(reset, true);
});
test("unexpired completed correction retains recovery snapshot protection", () => {
  const { page, elements } = setup();
  page.records = [{ id: "retained", kind: "correction", status: "completed", expired: false, created_at: 1 }];
  page.render();
  assert.match(elements["admin-records"].innerHTML, /data-admin-action="rollback"/);
  assert.doesNotMatch(elements["admin-records"].innerHTML, /data-admin-action="remove"/);
});
test("interrupted uncertain correction offers evidence review and recheck", () => {
  const { page, elements } = setup();
  page.records = [{ id: "review", kind: "correction", status: "needs_review", expired: false, created_at: 1 }];
  page.render();
  assert.match(elements["admin-records"].innerHTML, /中断待核验/);
  assert.match(elements["admin-records"].innerHTML, /data-admin-action="rollback"/);
  assert.doesNotMatch(elements["admin-records"].innerHTML, /data-admin-action="remove"/);
});

test("cancelling event source review leaves the original event and sends no job", async () => {
  const posts = []; const { page } = setup({ async post(path, body) { posts.push({ path, body }); } });
  const original = { id: "event", memory_ids: [7, 8], revision: 3, title: "original", stale: true };
  page.episodes = [original];
  page.editEpisodeMembers = async episode => { assert.equal(episode, original); return null; };
  page.fetch = async () => { throw Error("cancellation should not refresh"); };
  await page.action("rebuild", "event");
  assert.deepEqual(posts, []);
  assert.deepEqual(page.episodes, [original]);
});

test("event rebuild uses reviewed members and the revision from when review opened", async () => {
  const posts = []; const { page } = setup({ async post(path, body) { posts.push({ path, body }); } });
  page.episodes = [{ id: "event", memory_ids: [7, 8], revision: 3 }];
  page.editEpisodeMembers = async episode => {
    // A concurrent refresh must not silently authorize overwriting a newer event.
    episode.revision = 4;
    return { memory_ids: [9, 8], use_llm: false, title: "reviewed event" };
  };
  page.fetch = async () => {};
  await page.action("rebuild", "event");
  assert.deepEqual(posts, [{ path: "jobs/create", body: { kind: "episode", payload: {
    memory_ids: [9, 8], use_llm: false, title: "reviewed event", episode_id: "event", expected_revision: 3,
  } } }]);
});

test("a rejected event rebuild reports the error without changing the original record", async () => {
  const { page, elements } = setup({ async post() { throw Error("event version changed"); } });
  const original = { id: "event", memory_ids: [7], revision: 3, title: "original", summary: "original summary" };
  page.episodes = [original];
  page.editEpisodeMembers = async () => ({ memory_ids: [9], use_llm: true, title: "" });
  await page.run(() => page.action("rebuild", "event"));
  assert.equal(elements["admin-feedback"].textContent, "event version changed");
  assert.deepEqual(page.episodes, [original]);
  assert.equal(page.busy, false);
});

test("selected merge records expose detail, active cancel and eligible rollback actions", () => {
  const { page, elements } = setup();
  page.records = [
    { id: "active", kind: "selected_merge", status: "archiving", created_at: 1 },
    { id: "preview", kind: "selected_merge", status: "preview", created_at: 2 },
    { id: "done", kind: "selected_merge", status: "completed", expired: false, created_at: 3 },
    { id: "retry-undo", kind: "selected_merge", status: "rollback_failed", expired: false, created_at: 4 },
  ];
  page.render();
  const html = elements["admin-records"].innerHTML;
  assert.match(html, /data-admin-action="cancel-merge" data-operation-id="active"/);
  assert.match(html, /data-admin-action="rollback-merge" data-operation-id="done"/);
  assert.match(html, /data-admin-action="rollback-merge" data-operation-id="retry-undo"/);
  assert.doesNotMatch(html, /data-admin-action="rollback-merge" data-operation-id="active"/);
  assert.doesNotMatch(html, /data-admin-action="cancel-merge" data-operation-id="preview"/);
  assert.match(html, /data-admin-action="remove" data-operation-id="preview"/);
});

test("selected merge detail shows source evidence, output and real progress safely", async () => {
  const calls = [];
  const { page, elements } = setup({
    async get(path, params) {
      calls.push({ path, params });
      if (path === "operations/detail") return { id: "merge-1", kind: "selected_merge", status: "archiving", created_at: 1,
        payload: { members: [{ memory_id: 8, before: { text: "<script>old</script>" } }], summary: "<img src=x>", key_facts: ["fact"], topics: ["topic"] } };
      return { operation_id: "merge-1", status: "archiving", phase: "archiving", total: 2, completed: 1, can_cancel: true, can_rollback: false };
    },
  });
  await page.action("detail", "merge-1");
  const html = elements["admin-detail"].innerHTML;
  assert.deepEqual(calls.map(call => call.path), ["operations/detail", "merges/status"]);
  assert.match(html, /1\/2/);
  assert.match(html, /&lt;script&gt;old/);
  assert.match(html, /&lt;img/);
  assert.match(html, /data-admin-action="cancel-merge"/);
});

test("selected merge cancellation and rollback use merge endpoints", async () => {
  const posts = [];
  const { page } = setup({
    async post(path, body) { posts.push({ path, body }); },
    async get(path) { if (path === "operations") return []; if (path === "episodes") return []; return []; },
  });
  page.confirm = async () => true;
  page.fetch = async () => {};
  await page.action("cancel-merge", "active");
  await page.action("rollback-merge", "done");
  assert.deepEqual(posts, [
    { path: "merges/cancel", body: { operation_id: "active" } },
    { path: "merges/rollback", body: { operation_id: "done" } },
  ]);
});
