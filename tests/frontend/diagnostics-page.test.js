import assert from "node:assert/strict";
import test from "node:test";
import { DiagnosticsPage } from "../../pages/dashboard/modules/diagnostics-page.js";

function fixture(get) {
  globalThis.document = {};
  globalThis.window = { t: (key, ...args) => [key, ...args].join(" ") };
  const page = new DiagnosticsPage({ get });
  page.root = { innerHTML: "", querySelector: () => null };
  return page;
}

test("trace detail exposes scores and source navigation without showing raw queries", async () => {
  const page = fixture(async (path, params) => {
    assert.equal(path, "runtime/traces");
    assert.deepEqual(params, { limit: 20, details: 1, session_id: "qq:GroupMessage:42" });
    return { enabled: true, traces: [{ query: "private", session_id: "<group>", candidates: [
      { id: 42, score: 0.7, scores: { vector: 0.5, term: 0.8 } },
    ], injected_ids: [42], strategy: "image_caption", status: "injected", elapsed_ms: 10 }] };
  });
  page.traceSession = "qq:GroupMessage:42";
  await page.fetch();
  page.traceDetail = page.data.traces[0];
  page.render();
  assert.match(page.root.innerHTML, /vector 0.5/);
  assert.match(page.root.innerHTML, /data-memory-id="42"/);
  assert.match(page.root.innerHTML, /&lt;group&gt;/);
  assert.doesNotMatch(page.root.innerHTML, /private|<group>/);
});

test("lineage is available without traces and handles missing graph", async () => {
  const page = fixture(async (path, params) => {
    if (path === "runtime/traces") return { enabled: false, traces: [] };
    assert.equal(path, "memories/lineage");
    assert.deepEqual(params, { id: "42" });
    return { memory: { summary: "memory 42" }, sources: { messages: [{ text: "<message>" }] }, graph: null };
  });
  await page.fetch();
  assert.match(page.root.innerHTML, /diag-lineage-form/);
  await page.loadLineage("../bad");
  assert.match(page.root.innerHTML, /diag.invalidMemoryId/);
  await page.loadLineage("42");
  assert.match(page.root.innerHTML, /memory 42/);
  assert.match(page.root.innerHTML, /&lt;message&gt;/);
});

test("channel drilldown uses canonical group keys and exact session IDs for other channels", async () => {
  const calls = [];
  const page = fixture(async (path, params) => {
    calls.push({ path, params });
    return { channels: [], items: [], total: 0 };
  });
  page.channelQuery = "team";
  await page.activateTab("channels");
  assert.deepEqual(calls[0], { path: "channels", params: { q: "team", limit: 30, offset: 0 } });
  page.channel = { group: "qq:GroupMessage:42", scope: "group" };
  await page.fetch();
  assert.deepEqual(calls[1].params, { group: "qq:GroupMessage:42", status: "active", page: 1, page_size: 20 });
  page.channel = { group: null, scope: "legacy-channel" };
  await page.fetch();
  assert.deepEqual(calls[2].params, { session_id: "legacy-channel", status: "active", page: 1, page_size: 20 });
});

test("service status remains usable if audit is unavailable and shows only public metadata", async () => {
  const page = fixture(async path => {
    if (path === "external/audit") throw new Error("audit offline");
    return { service: { enabled: true, registered: true, available: true,
      grants: [{ label: "local", grant: "secret", origin: "qq:GroupMessage:1" }] } };
  });
  await page.activateTab("external");
  assert.match(page.root.innerHTML, /audit offline/);
  assert.match(page.root.innerHTML, /local/);
  assert.doesNotMatch(page.root.innerHTML, /secret/);
});

test("late requests and lineage results cannot replace the new tab", async () => {
  let finish, finishLineage;
  const page = fixture(async path => {
    if (path === "runtime/traces") return new Promise(resolve => { finish = resolve; });
    if (path === "memories/lineage") return new Promise(resolve => { finishLineage = resolve; });
    return { usage: { calls: 12, providers: { "<model>": 12 } }, timeout_seconds: null };
  });
  const slow = page.fetch();
  const lookup = page.loadLineage("42");
  await page.activateTab("usage");
  finish({ traces: [{ id: 1 }] });
  finishLineage({ memory: { summary: "old source" } });
  await Promise.all([slow, lookup]);
  assert.equal(page.data.usage.calls, 12);
  assert.equal(page.lineage, null);
  assert.match(page.root.innerHTML, /&lt;model&gt;/);
  assert.doesNotMatch(page.root.innerHTML, /old source|diag.usageTimeout/);
});
