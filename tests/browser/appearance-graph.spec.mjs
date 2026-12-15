/** End-to-end coverage against committed bundles and a synthetic AstrBot bridge. */
import assert from "node:assert/strict";
import {mkdirSync} from "node:fs";
import {join} from "node:path";
import {spawn} from "node:child_process";
import {createServer} from "node:net";
import {chromium} from "playwright-core";
import {installRedesignFixture} from "./redesign-fixture.mjs";

const output = process.env.DASHBOARD_ARTIFACT_DIR;
if (!output) throw Error("Set DASHBOARD_ARTIFACT_DIR to a task artifact directory");
mkdirSync(output, {recursive:true});
const probe = createServer();
await new Promise(resolve => probe.listen(0, "127.0.0.1", resolve));
const port = probe.address().port;
await new Promise(resolve => probe.close(resolve));
const url = "http://127.0.0.1:" + port + "/pages/dashboard/index.html";
const server = spawn(process.env.PYTHON || "python", ["tests/browser/serve.py", "--port", String(port)],
  {stdio:"ignore", windowsHide:true});
let browser, page;
function fixture() {
  const api = window.AstrBotPluginPage;
  const get = api.apiGet.bind(api);
  const groups = ["河岸读书会", "周末慢行小组", "摄影社"].map((group_name,i) => ({
    id:"qq:GroupMessage:" + (5131+i), group_id:String(5131+i), platform_id:"qq", group_name, count:6-i
  }));
  window.testGroups = [];
  api.apiGet = async (path, params = {}) => {
    if (path === "page/profiles/groups") return {items:groups.filter(g => !params.q ||
      g.group_id.includes(params.q) || g.group_name.includes(params.q)), has_more:false};
    const data = await get(path, params);
    if (path === "page/profiles/users" || path === "page/profiles") window.testGroups.push([path,params.group]);
    if (path === "page/config") {
      data.sections[0].fields.push({path:"user_profile.extra", type:"int", label:"档案上限", common:false, default:2, value:3});
    }
    return data;
  };
}
try {
  for (let i=0;i<100;i++) {
    try { if ((await fetch(url)).ok) break; } catch {}
    await new Promise(resolve => setTimeout(resolve,100));
  }
  browser = await chromium.launch({headless:true, args:["--enable-unsafe-swiftshader","--use-angle=swiftshader"],
    executablePath:process.env.CHROMIUM_EXECUTABLE_PATH || (process.platform === "win32"
      ? "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe" : undefined)});
  page = await browser.newPage({viewport:{width:1180,height:810},reducedMotion:"reduce"});
  await page.addInitScript('(' + installRedesignFixture + ')();(' + fixture + ')();');
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  page.on("console", m => { if (m.type() === "error") console.error(m.text().slice(0,240)); });
  page.setDefaultTimeout(12000);
  const shot = name => page.screenshot({path:join(output,name+".png")});
  await page.goto(url);
  await page.waitForFunction(() => document.querySelector("#gs-total")?.textContent === "1286");
  assert.equal(await page.locator("#graph-space-controls").isVisible(),false);
  await page.click("#theme-customize");
  assert.equal(await page.locator(".theme-presets button").count(),8);
  await page.click('[data-appearance="skin"][data-value="pink"]');
  await page.waitForSelector('[data-appearance="skin"][data-value="pink"][aria-pressed="true"]');
  await shot("appearance");
  for(const skin of ["archive","studio","macos","paper","lightstudio","terminal","ink"]) {
    await page.click('[data-appearance="skin"][data-value="'+skin+'"]');
    assert.equal(await page.locator("#skin-select").inputValue(),skin);
  }
  await page.click('[data-appearance="density"][data-value="compact"]');
  await page.click('[data-tab="extra"]');
  await page.setInputFiles("#theme-import", {name:"test.json",mimeType:"application/json",
    buffer:Buffer.from(JSON.stringify({style:"studio",mode:"dark",css:"body { --fixture: applied; }"}))});
  await page.waitForSelector("#theme-status:not([hidden])");
  assert.equal(await page.locator("#skin-select").inputValue(),"lightstudio");
  assert.equal(await page.evaluate(()=>getComputedStyle(document.body).getPropertyValue("--fixture")),"");
  await page.click('[data-action="reset"]');
  await page.keyboard.press("Escape");
  await page.selectOption("#skin-select","ink");
  await page.reload();
  await page.waitForFunction(() => !document.querySelector("#graph-node-list").disabled);
  assert.equal(await page.locator("#skin-select").inputValue(),"ink");
  await page.selectOption("#graph-mode","3d");
  await page.waitForFunction(() => window.Graph3D?.getDiagnostics().ready);
  const graph = await page.evaluate(()=>window.Graph3D.getDiagnostics());
  assert.ok(graph.sourceNodes > 0 && graph.sourceEdges > 0);
  assert.equal(graph.motion,false);
  await page.click("#graph-motion");
  await page.click("#graph-links-visible");
  assert.ok(await page.evaluate(()=>window.Graph3D.motionEnabled && window.Graph3D.showAllRelations));
  await page.click("#graph-reset-camera");
  await shot("starmap");
  await page.click("#graph-node-list");
  await page.fill("#graph-nodes-query","林舟");
  await page.click("#graph-nodes-options button");
  await page.waitForSelector('#peek-panel[aria-hidden="false"]');
  await page.keyboard.press("Escape");
  await page.selectOption("#graph-mode","2d");
  await page.waitForFunction(()=>!window.Graph3D.getDiagnostics().active);
  assert.equal(await page.locator("#graph-canvas").isVisible(),true);
  // A renderer that loses its context must return to a usable 2D graph.
  await page.selectOption("#graph-mode","3d");
  await page.waitForFunction(() => window.Graph3D?.getDiagnostics().active);
  await page.evaluate(()=>window.Graph3D.canvas.dispatchEvent(new Event("webglcontextlost")));
  await page.waitForFunction(()=>document.querySelector("#graph-mode").value === "2d" && !window.Graph3D);
  await page.click('[data-page="profiles"]');
  await page.click('[data-quick-group="0"]');
  await page.waitForFunction(()=>window.testGroups.at(-1)?.[1] === "qq:GroupMessage:5131");
  await shot("profile-groups");
  await page.click("#profile-group-picker");
  await page.fill("#profile-group-query","5132");
  await page.waitForFunction(()=>document.querySelectorAll("#profile-group-options button").length === 2);
  await page.press("#profile-group-query","Enter");
  await page.waitForFunction(()=>window.testGroups.at(-1)?.[1] === "qq:GroupMessage:5132");
  await page.click('[data-profile-user="0"]');
  await page.click('[data-profile-category="preference"]');
  assert.deepEqual(await page.evaluate(()=>window.testGroups.at(-1)),["page/profiles","qq:GroupMessage:5132"]);
  await page.click("#profile-person-close");
  await page.click("#profile-group-clear");
  await page.waitForFunction(()=>!window.testGroups.at(-1)?.[1]);
  await page.click('[data-page="settings"]');
  const extra = '[data-setting-path="user_profile.extra"]';
  await page.waitForSelector('[data-setting-path="user_profile.enabled"]');
  assert.equal(await page.locator(extra).count(),0);
  await page.click('[data-settings-tab="advanced"]');
  await page.selectOption("#settings-category","user_profile");
  await page.fill(extra,"9");
  await page.click('[data-settings-tab="modified"]');
  assert.equal(await page.locator(extra).inputValue(),"9");
  await page.click('[data-reset-path="user_profile.extra"]');
  await page.click('[data-settings-tab="advanced"]');
  assert.equal(await page.locator(extra).inputValue(),"2");
  await shot("advanced");
  await page.setViewportSize({width:375,height:640});
  await page.click("#sidebar-toggle");
  await page.click('[data-page="profiles"]');
  await page.click("#profile-group-picker");
  await shot("group-mobile");
  await page.keyboard.press("Escape");
  await page.click("#sidebar-toggle");
  await page.click("#theme-customize");
  assert.equal(await page.evaluate(()=>{const el=document.querySelector("#theme-dialog");return el.scrollWidth<=el.clientWidth+1;}),true);
  await shot("appearance-mobile");
  assert.deepEqual(errors,[]);
  console.log("PASS themes, import safety, 3D layout, shared node inspector, group search and exact scope, settings drafts, mobile");
} catch(err) {
  if (page) await page.screenshot({path:join(output,"appearance-error.png")}).catch(()=>{});
  throw err;
} finally {
  await browser?.close();
  server.kill();
}
