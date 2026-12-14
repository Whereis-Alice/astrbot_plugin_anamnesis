/** Runtime management, independent skins and responsive layout on the bundled dashboard. */
import assert from 'node:assert/strict';
import {mkdirSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {spawn} from 'node:child_process';
import {pathToFileURL} from 'node:url';
import {createServer} from 'node:net';
import {installRedesignFixture} from './redesign-fixture.mjs';

const {chromium} = await import(process.env.PLAYWRIGHT_MODULE_PATH
  ? pathToFileURL(process.env.PLAYWRIGHT_MODULE_PATH).href : 'playwright-core');
const output = process.env.DASHBOARD_ARTIFACT_DIR;
if (!output) throw Error('Set DASHBOARD_ARTIFACT_DIR to a task artifact directory');
mkdirSync(output, {recursive: true});
let server, browser, base;
const checks = [], failures = [];

async function freePort() {
  const probe = createServer();
  await new Promise((resolve, reject) => probe.once('error', reject).listen(0, '127.0.0.1', resolve));
  const port = probe.address().port;
  await new Promise(resolve => probe.close(resolve));
  return port;
}

function installRuntimeBridge() {
  const bridge = window.AstrBotPluginPage;
  const apiGet = bridge.apiGet.bind(bridge), apiPost = bridge.apiPost.bind(bridge);
  const calls = [];
  const jobs = [];
  const grants = [];
  let sequence = 0, failStatus = true;
  window.runtimeCalls = calls;
  bridge.apiGet = async (path, params = {}) => {
    calls.push({method: 'GET', path, params});
    if (path === 'page/runtime/status') {
      if (failStatus) {
        failStatus = false;
        throw new Error('<img id="runtime-xss" src=x onerror="window.runtimePwned=1">');
      }
      return {summary_jobs: jobs.map(job => ({...job})),
        recall_traces: [{id: 1, timestamp: 1792987200, session_id: '<svg id="trace-xss">', status: 'injected',
          strategy: 'image_caption', query: 'secret query must stay hidden', input_query_chars: 0, query_chars: 29,
          image_caption_count: 1, candidates: [{id: '<img id="candidate-xss">', score: .812}],
          followup_ids: [22, '<b id="followup-xss">'], episode_ids: [], injected_ids: [22], elapsed_ms: 41,
          injection_method: 'context_append', error_type: '<script id="trace-error-xss">'}],
        service: {available: true, enabled: true, registered: true, grants: grants.map(grant => ({...grant}))}};
    }
    if (path === 'page/runtime/summary/status') {
      const job = jobs.find(item => item.operation_id === params.operation_id);
      if (!job) throw new Error('missing job');
      job.polls = (job.polls || 0) + 1;
      if (job.session_id === 'slow-session') {
        job.status = 'running'; job.stage = 'summarizing'; job.completed_windows = 1;
      } else if (job.polls === 1) {
        job.status = 'running'; job.stage = 'summarizing'; job.completed_windows = 1;
      } else {
        job.status = 'completed'; job.stage = 'completed'; job.completed_windows = job.total_windows;
        job.memory_ids = [801, 802];
      }
      return {...job};
    }
    if (path === 'page/runtime/traces') return [{id: 2, timestamp: 1792987200, session_id: params.session_id || 'safe-session', status: 'timeout',
      strategy: 'followup_continuity', query: 'private query text', input_query_chars: 18, query_chars: 42,
      image_caption_count: 0, candidates: [{id: 51, score: .7}], followup_ids: [51], injected_ids: [], elapsed_ms: 5000,
      error_type: 'TimeoutError', reason: 'provider timeout'}];
    return apiGet(path, params);
  };
  bridge.apiPost = async (path, body = {}) => {
    calls.push({method: 'POST', path, body});
    if (path === 'page/runtime/summary') {
      const job = {operation_id: `summary-${++sequence}`, kind: 'summary', trigger: 'manual', session_id: body.session_id,
        status: 'queued', stage: 'queued', total_windows: body.session_id === 'slow-session' ? 4 : 2,
        completed_windows: 0, created_at: 1792987200, memory_ids: []};
      jobs.unshift(job);
      return {...job};
    }
    if (path === 'page/runtime/grants') {
      const grant = {id: 'grant-1', label: body.label, origin: body.origin, persona_id: body.persona_id,
        background: body.background, created_at: 1792987200, expires_at: 1795579200};
      grants.unshift(grant);
      return {...grant, grant: 'grant-1.<img id="token-xss" src=x onerror="window.tokenPwned=1">'};
    }
    if (path === 'page/runtime/grants/revoke') {
      const index = grants.findIndex(grant => grant.id === body.grant_id);
      if (index >= 0) grants.splice(index, 1);
      return {revoked: true};
    }
    return apiPost(path, body);
  };
}

async function navigate(page, name) {
  if (page.viewportSize().width <= 760) await page.locator('#sidebar-toggle').click();
  await page.locator(`.nav-item[data-page="${name}"]`).click();
  await page.waitForFunction(name => document.querySelector('.page.active')?.id === `page-${name}`, name);
}

async function noOverflow(page) {
  const metrics = await page.evaluate(() => ({width: innerWidth, root: document.documentElement.scrollWidth, body: document.body.scrollWidth}));
  assert.ok(metrics.root <= metrics.width + 1 && metrics.body <= metrics.width + 1,
    `horizontal overflow: ${JSON.stringify(metrics)}`);
}

try {
  if (process.env.DASHBOARD_BASE_URL) base = process.env.DASHBOARD_BASE_URL;
  else {
    const port = await freePort();
    base = `http://127.0.0.1:${port}`;
    server = spawn(process.env.PYTHON || 'python', ['tests/browser/serve.py', '--port', String(port)],
      {stdio: 'ignore', windowsHide: true});
    for (let i = 0; i < 100; i++) {
      try { await fetch(base); break; }
      catch { await new Promise(resolve => setTimeout(resolve, 100)); }
    }
  }
  browser = await chromium.launch({headless: true, executablePath:
    process.env.CHROMIUM_EXECUTABLE_PATH || (process.platform === 'win32'
      ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' : undefined)});

  const context = await browser.newContext({viewport: {width: 1180, height: 820}, reducedMotion: 'reduce'});
  await context.addInitScript(installRedesignFixture);
  await context.addInitScript(installRuntimeBridge);
  const page = await context.newPage(), errors = [];
  page.setDefaultTimeout(8000);
  page.on('pageerror', error => errors.push(error.message));
  try {
    await page.goto(`${base}/pages/dashboard/index.html?theme=dark`);
    await page.waitForFunction(() => document.getElementById('gs-total')?.textContent === '1286');
    assert.equal(await page.locator('html').getAttribute('data-skin'), 'archive');
    assert.equal(await page.locator('html').getAttribute('data-theme'), 'dark');

    await page.locator('#skin-select').selectOption('studio');
    assert.equal(await page.locator('html').getAttribute('data-skin'), 'studio');
    await page.locator('#theme-toggle').click();
    assert.equal(await page.locator('html').getAttribute('data-theme'), 'light');
    await page.reload();
    await page.waitForFunction(() => document.getElementById('gs-total')?.textContent === '1286');
    assert.equal(await page.locator('html').getAttribute('data-skin'), 'studio');
    assert.equal(await page.locator('html').getAttribute('data-theme'), 'light');
    await page.locator('#skin-select').selectOption('archive');
    assert.equal(await page.locator('html').getAttribute('data-theme'), 'light');

    await navigate(page, 'runtime');
    await page.waitForFunction(() => document.querySelector('#runtime-operation-feedback')?.textContent.includes('runtime-xss'));
    assert.equal(await page.locator('#runtime-xss').count(), 0, 'status error renders as text');
    await page.locator('#runtime-refresh').click();
    await page.waitForFunction(() => document.querySelector('#runtime-service-badge')?.textContent === '服务可用');
    assert.equal(await page.locator('.runtime-trace-record').count(), 1);
    assert.equal(await page.locator('#trace-xss, #candidate-xss, #followup-xss, #trace-error-xss').count(), 0);
    assert.equal((await page.locator('#runtime-trace-list').textContent()).includes('secret query must stay hidden'), false);
    assert.ok((await page.locator('#runtime-trace-list').textContent()).includes('22'));

    await page.locator('#runtime-summary-session').fill('qq:GroupMessage:<img id="session-xss">');
    await page.locator('#runtime-summary-form button[type="submit"]').click();
    await page.waitForFunction(() => document.querySelector('#runtime-job-list')?.textContent.includes('已完成 1/2 个窗口'));
    await page.waitForFunction(() => document.querySelector('#runtime-job-list')?.textContent.includes('已完成 2/2 个窗口'));
    assert.equal(await page.locator('#session-xss').count(), 0, 'session ID is escaped');
    assert.ok((await page.locator('#runtime-job-list').textContent()).includes('801, 802'));

    await page.locator('#runtime-origin').fill('qq:GroupMessage:123456');
    await page.locator('#runtime-persona').fill('persona:read-only');
    await page.locator('#runtime-grant-label').fill('<img id="grant-xss">');
    await page.locator('#runtime-grant-form button[type="submit"]').click();
    const tokenDialog = page.locator('.runtime-token-dialog');
    await tokenDialog.waitFor();
    assert.ok((await tokenDialog.textContent()).includes('grant-1.<img id="token-xss"'));
    assert.equal(await page.locator('#token-xss, #grant-xss').count(), 0);
    assert.equal(await page.evaluate(() => [...Object.values(localStorage), ...Object.values(sessionStorage)]
      .some(value => value.includes('grant-1.'))), false, 'full token never enters browser storage');
    await page.evaluate(() => window.dispatchEvent(new Event('pagehide')));
    assert.equal(await page.locator('.runtime-token-dialog').count(), 0);
    assert.equal((await page.locator('body').textContent()).includes('grant-1.<img id="token-xss"'), false);
    assert.ok((await page.locator('#runtime-grant-list').textContent()).includes('<img id="grant-xss">'));
    await page.evaluate(() => window.dispatchEvent(new Event('pageshow')));
    await page.waitForFunction(() => window.runtimeCalls.filter(call => call.path === 'page/runtime/status').length >= 3);
    assert.equal(await page.locator('.runtime-token-dialog').count(), 0, 'status refresh never restores the token');

    await page.locator('#runtime-trace-session').fill('safe-session');
    await page.locator('#runtime-trace-form button').click();
    await page.waitForFunction(() => document.querySelector('#runtime-trace-list')?.textContent.includes('TimeoutError'));
    assert.equal((await page.locator('#runtime-trace-list').textContent()).includes('private query text'), false);
    assert.ok((await page.locator('#runtime-trace-list').textContent()).includes('provider timeout'));

    await page.locator('#runtime-summary-session').fill('slow-session');
    await page.locator('#runtime-summary-form button[type="submit"]').click();
    await page.waitForFunction(() => window.runtimeCalls.filter(call => call.path === 'page/runtime/summary/status').length >= 3);
    const beforeLeave = await page.evaluate(() => window.runtimeCalls.filter(call => call.path === 'page/runtime/summary/status').length);
    await navigate(page, 'graph');
    await page.waitForTimeout(2200);
    const afterLeave = await page.evaluate(() => window.runtimeCalls.filter(call => call.path === 'page/runtime/summary/status').length);
    assert.equal(afterLeave, beforeLeave, 'polling stops when runtime page is left');
    await navigate(page, 'runtime');
    await page.waitForFunction(beforeLeave => window.runtimeCalls.filter(call => call.path === 'page/runtime/summary/status').length > beforeLeave, beforeLeave);

    await page.screenshot({path: join(output, 'runtime-desktop.png'), animations: 'disabled'});
    assert.deepEqual(errors, [], 'no browser JavaScript errors');
    checks.push('PASS desktop: independent skin/theme persistence, runtime progress and traces, token lifecycle, retry and paused polling');
  } catch (error) {
    failures.push(`desktop: ${error.message}`);
    await page.screenshot({path: join(output, 'FAIL-runtime-desktop.png'), animations: 'disabled'});
  } finally { await context.close(); }

  const invalidContext = await browser.newContext({viewport: {width: 390, height: 560}, reducedMotion: 'reduce'});
  await invalidContext.addInitScript(installRedesignFixture);
  await invalidContext.addInitScript(() => localStorage.setItem('anamnesis:skin', 'unsupported'));
  await invalidContext.addInitScript(installRuntimeBridge);
  const mobile = await invalidContext.newPage();
  try {
    await mobile.goto(`${base}/pages/dashboard/index.html`);
    await mobile.waitForFunction(() => document.getElementById('gs-total')?.textContent === '1286');
    assert.equal(await mobile.locator('html').getAttribute('data-skin'), 'archive', 'unknown skin falls back to archive');
    await navigate(mobile, 'runtime');
    await mobile.waitForFunction(() => window.runtimeCalls.some(call => call.path === 'page/runtime/status'));
    await mobile.locator('#runtime-refresh').click();
    await mobile.locator('#runtime-service-badge').waitFor();
    await noOverflow(mobile);
    for (const selector of ['#runtime-summary-session', '#runtime-origin', '#runtime-persona', '#runtime-refresh']) {
      const control = mobile.locator(selector);
      await control.scrollIntoViewIfNeeded();
      const box = await control.boundingBox();
      assert.ok(box && box.x >= -1 && box.x + box.width <= 390 + 1,
        `${selector} exceeds mobile width: ${JSON.stringify(box)}`);
    }
    await mobile.screenshot({path: join(output, 'runtime-mobile.png'), animations: 'disabled'});
    checks.push('PASS 390x560: unknown skin fallback, runtime controls, no horizontal overflow');
  } catch (error) {
    failures.push(`mobile: ${error.message}`);
    await mobile.screenshot({path: join(output, 'FAIL-runtime-mobile.png'), animations: 'disabled'});
  } finally { await invalidContext.close(); }
} finally {
  writeFileSync(join(output, 'upstream-workspace-results.json'), JSON.stringify({checks, failures}, null, 2) + '\n');
  await browser?.close();
  server?.kill();
}
console.log(checks.join('\n'));
assert.deepEqual(failures, [], failures.join('\n'));
