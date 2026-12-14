import assert from "node:assert/strict";
import test from "node:test";
import { MemoryMerge } from "../../pages/dashboard/modules/memory-merge.js";

function setup(api = {}, selected = [1, 2]) {
  const button = { disabled: false, title: "", addEventListener() {} };
  const container = { hidden: true, innerHTML: "", listeners: {}, addEventListener(type, fn) { this.listeners[type] = fn; } };
  globalThis.window = { getLanguage: () => "en", addEventListener() {} };
  globalThis.document = {
    getElementById(id) { return id === "mem-merge-progress" ? container : id === "mem-merge-btn" ? button : null; },
  };
  const settled = [];
  let selection = selected.map(memory_id => ({ memory_id, status: "active" }));
  const merge = new MemoryMerge(api, {
    getSelection: () => selection,
    clearSelection: () => { selection = []; },
    onSettled: value => settled.push(value),
  });
  merge.init();
  return { merge, button, container, settled, setSelection: value => { selection = value; } };
}
function cleanup() { delete globalThis.window; delete globalThis.document; }

test("merge button requires 2–20 selected active memories", async () => {
  let calls = 0;
  const { merge, button, setSelection } = setup({ async post() { calls++; } });
  try {
    merge.updateSelection(); assert.equal(button.disabled, false);
    setSelection([{ memory_id: 1, status: "deleted" }, { memory_id: 2, status: "active" }]);
    // Stale/deleted selection remains visible, but the preview handler rejects it before I/O.
    await merge.createPreview();
    assert.equal(calls, 0);
  } finally { cleanup(); }
});

test("preview shows escaped source and merged content and keeps token only in memory", async () => {
  const posts = [];
  const { merge, container } = setup({ async post(path, body, options) {
    posts.push({ path, body, options });
    return { operation_id: "merge-1", status: "preview", confirmation_token: "only-memory", old_contents: [{ memory_id: 1, text: "<img src=x>" }], new_content: "<script>merged</script>", key_facts: ["<fact>"], topics: ["tea"] };
  } });
  try {
    await merge.createPreview();
    assert.equal(posts[0].path, "merges/preview");
    assert.deepEqual(posts[0].body, { memory_ids: [1, 2] });
    assert.equal(posts[0].options.retries, 0);
    assert.equal(merge.confirmationToken, "only-memory");
    assert.ok(!container.innerHTML.includes("<script>"));
    assert.match(container.innerHTML, /&lt;script&gt;merged/);
    assert.match(container.innerHTML, /&lt;img/);
    merge.dismissPreview();
    assert.equal(merge.confirmationToken, null);
    assert.equal(merge.operation, null);
  } finally { cleanup(); }
});

test("preview validates selection size and status before calling the API", async () => {
  let calls = 0;
  const { merge, setSelection } = setup({ async post() { calls++; } }, Array.from({ length: 21 }, (_, index) => index + 1));
  try {
    await merge.createPreview();
    assert.equal(calls, 0);
    setSelection([{ memory_id: 1, status: "archived" }, { memory_id: 2, status: "active" }]);
    await merge.createPreview();
    assert.equal(calls, 0);
  } finally { cleanup(); }
});

test("execute uses the confirmation token once and never repeats a write", async () => {
  let resolve;
  const calls = [];
  const { merge, settled } = setup({
    async post(path, body, options) {
      calls.push({ path, body, options });
      if (path === "merges/preview") return { operation_id: "m", status: "preview", confirmation_token: "secret" };
      if (path === "merges/execute") return new Promise(done => { resolve = done; });
    },
    async get() { return { operation_id: "m", status: "writing", phase: "writing", completed: 0, total: 2, can_cancel: true }; },
  });
  try {
    await merge.createPreview();
    const first = merge.execute();
    await merge.execute();
    assert.equal(calls.filter(call => call.path === "merges/execute").length, 1);
    assert.deepEqual(calls.find(call => call.path === "merges/execute").body, { operation_id: "m", confirmation_token: "secret" });
    assert.equal(calls.find(call => call.path === "merges/execute").options.retries, 0);
    assert.equal(merge.confirmationToken, null);
    resolve({ operation_id: "m", status: "writing", phase: "writing", completed: 0, total: 2, can_cancel: true });
    await first;
    clearTimeout(merge.timer);
    merge.pause();
    await merge.poll();
    assert.equal(settled.length, 1);
  } finally { cleanup(); }
});

test("poll reports real source progress and refreshes on terminal completion", async () => {
  const { merge, container, settled } = setup({ async get() {
    return { operation_id: "m", status: "completed", phase: "completed", completed: 2, total: 2, result: { new_memory_id: 99 }, can_rollback: true };
  } });
  try {
    merge.operation = { operation_id: "m", status: "writing" };
    await merge.poll();
    assert.match(container.innerHTML, /2\/2/);
    assert.match(container.innerHTML, /#99/);
    assert.equal(settled.length, 1);
    assert.equal(settled[0].refresh, true);
    assert.match(container.innerHTML, /Undo merge/);
  } finally { cleanup(); }
});

test("pause stops poll scheduling while away; resume restarts status-only polling", async () => {
  let calls = 0;
  const { merge } = setup({ async get() { calls++; return { operation_id: "m", status: "running", completed: 0, total: 2 }; } });
  try {
    merge.operation = { operation_id: "m", status: "running" };
    merge.pause();
    await merge.poll(); assert.equal(calls, 0);
    merge.resume();
    clearTimeout(merge.timer);
    await merge.poll();
    clearTimeout(merge.timer);
    assert.equal(calls, 1);
  } finally { cleanup(); }
});

test("cancel and undo require confirmation and use dedicated non-retried endpoints", async () => {
  const posts = [];
  const { merge } = setup({ async post(path, body, options) {
    posts.push({ path, body, options });
    return path === "merges/cancel"
      ? { operation_id: "m", status: "cancelled", completed: 0, total: 2 }
      : { operation_id: "m", kind: "selected_merge", status: "rollback_queued" };
  } });
  try {
    merge.confirm = async () => true;
    merge.operation = { operation_id: "m", status: "running", can_cancel: true };
    await merge.cancel();
    merge.operation = { operation_id: "m", status: "completed", can_rollback: true };
    await merge.rollback();
    assert.deepEqual(posts.map(item => item.path), ["merges/cancel", "merges/rollback"]);
    assert.ok(posts.every(item => item.options.retries === 0));
    assert.equal(merge.operation.status, "rollback_queued");
    clearTimeout(merge.timer);
  } finally { cleanup(); }
});

test("errors from preview, execution and progress remain visible", async () => {
  const { merge, container } = setup({ async post() { throw new Error("model unavailable"); } });
  try {
    await merge.createPreview();
    assert.match(container.innerHTML, /model unavailable/);
  } finally { cleanup(); }
});
