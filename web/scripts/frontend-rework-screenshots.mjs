// Standalone synthetic UI checks: no backend, real captures, or Playwright config.
import { chromium, expect } from '@playwright/test';
import { createServer } from 'vite';
import react from '@vitejs/plugin-react';
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const output = process.argv[2] && path.resolve(process.argv[2]);
process.chdir(root); // Tailwind resolves config and content relative to web/.
if (!output) throw new Error('Pass a screenshot output directory');
await mkdir(output, { recursive: true });
const envDir = await mkdtemp(path.join(tmpdir(), 'chaosgen-synthetic-ui-'));
const server = await createServer({ configFile: false, root, envDir, plugins: [react()],
  define: { 'import.meta.env.VITE_CHAOSGEN_SYNTHETIC_DEMO': JSON.stringify(process.env.SYNTHETIC_DEMO_SCREENSHOTS ? '1' : '0') },
  server: { host: '127.0.0.1', port: 0, strictPort: false } });
let browser;
try {
  await server.listen();
  const origin = `http://127.0.0.1:${server.httpServer.address().port}`;
  browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: Number(process.env.UI_WIDTH || 1440), height: Number(process.env.UI_WIDTH || 1440) < 540 ? 844 : 1100 }, serviceWorkers: 'block' });
  let scenario = 'success';
  let releaseQueue;
  let releaseCatalog;
  let releaseHistory;
  let releaseStatus;
  let releaseCapture;
  const unexpected = [];
  const review = { summary: { source_label: 'Synthetic UI example — no real model was run', lookback_hours: 1,
    metric_series: 4, total_samples: 240, feature_rows: 60, log_streams: 0,
    clustering_label: 'Frozen candidate', anomalies_found: 0, gatekeeper_line: 'Not used',
    model_effective: 'synthetic-reference', telemetry_quality: { policy_id: 'unassessed', coverage_ratio: 0.98 } },
    anomalies: [], clusters: [], timeline: [], gatekeeper: [], descriptions: [], compile_results: [], scenarios: [] };
  const settings = { llm_provider: 'ollama', connect: { primary_driver: 'kubernetes',
    kubernetes: { kubeconfig: 'synthetic-config', context: 'synthetic', default_namespace: 'synthetic' } } };
  await context.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== origin) return route.abort();
    if (!url.pathname.startsWith('/v1/') && url.pathname !== '/health') return route.continue();
    if (process.env.SYNTHETIC_DEMO_SCREENSHOTS) { unexpected.push(`${request.method()} ${url.pathname}`); return route.abort(); }
    if (url.pathname === '/v1/events/stream') return route.fulfill({ contentType: 'text/event-stream', body: ': synthetic\n\n' });
    const json = body => route.fulfill({ json: body });
    const fail = detail => route.fulfill({ status: 503, json: { detail } });
    if (url.pathname === '/v1/telemetry/analyze-capture') {
      if (scenario === 'conflict') return route.fulfill({ status: 409, json: { detail: 'Queue contains 1 unapproved scenario(s)' } });
      if (scenario === 'loading') await new Promise(resolve => { releaseCapture = resolve; });
      if (url.searchParams.get('analysis_mode') === 'selected') return json({ analyzed: true,
        analysis_mode: 'selected', metric_series: 4, log_streams: 0, anomalies_found: 0,
        generated_experiments_count: 0, replaced_unapproved_count: 0, review });
      if (scenario === 'refusal') return route.fulfill({ status: 422, json: { detail: 'UNSUPPORTED_PROFILE: NO_REGISTERED_BUNDLES' } });
      if (scenario === 'error') return fail('Synthetic analysis service unavailable');
      return json({ analyzed: true, metric_series: 4, log_streams: 0, anomalies_found: 0,
        generated_experiments_count: 0, replaced_unapproved_count: 0, review,
        candidate_details: { selection: { bundle_id: 'synthetic-reference', reason: 'KEEP_CURRENT', profile: 'synthetic' } } });
    }
    if (url.pathname === '/health') return json({ status: 'ok' });
    if (url.pathname === '/v1/telemetry/check') return json({ prometheus: { connected: false }, loki: { connected: false } });
    if (request.method() !== 'GET') { unexpected.push(`${request.method()} ${url.pathname}`); return route.abort(); }
    if (url.pathname === '/v1/catalog') {
      if (scenario === 'library-error') return fail('Synthetic library unavailable');
      if (scenario === 'library-loading') await new Promise(resolve => { releaseCatalog = resolve; });
      if (scenario === 'library-empty') return json({ count: 0, scenarios: [] });
      return json({ count: 1, scenarios: [{ name: 'Synthetic network delay', description: 'Synthetic UI fixture, not a qualified lab scenario.', architecture: 'synthetic', fault_type: 'network_latency', tags: ['synthetic'], source: 'synthetic' }] });
    }
    if (url.pathname === '/v1/runs/active/log') return json({ state: scenario === 'run-active' ? 'injecting' : 'idle', active: scenario === 'run-active', sources: ['synthetic'], lines: scenario === 'run-active' ? ['Synthetic UI output only. No fault was injected.'] : [] });
    if (url.pathname === '/v1/settings') return json({ settings });
    if (url.pathname === '/v1/status') {
      if (scenario === 'run-loading') await new Promise(resolve => { releaseStatus = resolve; });
      return ['dashboard-error', 'run-error'].includes(scenario) ? fail('Synthetic status unavailable') : json({ state: scenario === 'run-active' ? 'injecting' : 'idle', pending_count: 0 });
    }
    if (url.pathname === '/v1/pending') {
      if (scenario === 'arm-confirmation') return json({ state: 'pending_approval', count: 1, pending: [{ index: 0, scenario_id: 'a'.repeat(64), name: 'Synthetic confirmation only', target: 'synthetic-service', namespace: 'synthetic', fault_types: ['network_latency'], consumed: false, origin: 'catalog', readiness_state: 'ready', arm_allowed: true }] });
      if (scenario === 'queue-error') return fail('Synthetic queue unavailable');
      if (scenario === 'queue-loading') await new Promise(resolve => { releaseQueue = resolve; });
      return json({ state: 'idle', count: 0, pending: [] });
    }
    if (url.pathname === '/v1/experiments/history') {
      if (scenario === 'history-error') return fail('Synthetic history unavailable');
      if (scenario === 'history-loading') await new Promise(resolve => { releaseHistory = resolve; });
      if (scenario === 'history-row') return json({ count: 1, runs: [{ run_id: 'synthetic-run', name: 'Synthetic result example', actor: 'synthetic operator', started_at: '2026-11-03T10:00:00Z', duration_seconds: 30, path_used: 'operator_direct', status: 'COMPLETED', outcome: 'PASS', notes: 'Synthetic illustration only. No resilience evidence.' }] });
      return json({ count: 0, runs: [] });
    }
    if (url.pathname === '/v1/audit/recent') return json({ count: 0, events: [] });
    if (url.pathname === '/v1/audit/summary') return json({ all: 0, total: 0, pass: 0, fail: 0, partial: 0, no_target: 0, inconclusive: 0 });
    if (url.pathname === '/v1/telemetry/ready') return json({ ready: false, prometheus_configured: false, loki_configured: false });
    if (url.pathname === '/v1/telemetry/check') return json({ prometheus: { connected: false, message: 'Synthetic disconnected' }, loki: { connected: false } });
    if (url.pathname === '/v1/ml-models') return json({ models: [{ label: 'None (Dynamic Fit)', path: '' }] });
    if (url.pathname === '/v1/lab/mesh') return json({ state: 'absent', can_prepare: false, can_teardown: false, binding: { available: false } });
    if (url.pathname === '/v1/verdict/last') return route.fulfill({ status: 404, json: { detail: 'No synthetic verdict' } });
    unexpected.push(`${request.method()} ${url.pathname}`);
    return route.abort();
  });
  const page = await context.newPage();
  const capture = page.locator('section[aria-labelledby="capture-heading"]');
  async function assertLayout() {
    const sizes = await page.evaluate(() => ({ viewport: innerWidth, page: document.documentElement.scrollWidth,
      main: document.querySelector('main').clientWidth, scroll: document.querySelector('main').scrollWidth }));
    expect(sizes.page).toBeLessThanOrEqual(sizes.viewport + 1);
    expect(sizes.scroll).toBeLessThanOrEqual(sizes.main + 1);
  }
  if (process.env.SYNTHETIC_DEMO_SCREENSHOTS) {
    await page.goto(`${origin}/telemetry`);
    await expect(page.getByText(/Synthetic UI demo. In-memory/)).toBeVisible();
    await capture.getByRole('button', { name: 'Load success example' }).click();
    await capture.getByRole('checkbox').check();
    await capture.getByRole('button', { name: 'Analyze capture', exact: true }).click();
    await expect(capture.getByText('Last result', { exact: true })).toBeVisible();
    await expect(capture.getByText('Model: synthetic-demo-reference', { exact: true })).toHaveCount(1);
    await expect(capture.getByText('Mode used: Adaptive capture', { exact: true })).toHaveCount(1);
    await assertLayout();
    await page.screenshot({ path: path.join(output, 'synthetic-demo-success.png'), animations: 'disabled' });
    const download = page.waitForEvent('download');
    await capture.getByTestId('review-export-btn').click();
    const stream = await (await download).createReadStream();
    let body = ''; for await (const chunk of stream) body += chunk.toString();
    expect(JSON.parse(body).synthetic_demo).toBe(true);
    await page.getByRole('link', { name: 'Choose from the Scenario library' }).click();
    await page.getByRole('button', { name: 'Stage for HITL Approval' }).click();
    await expect(page.getByRole('tab', { name: 'Approvals' })).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByText('requires_setup')).toBeVisible();
    await expect(page.getByTestId('arm-approve-0')).toBeDisabled();
    await page.getByTestId('arm-approve-0').scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(output, 'synthetic-demo-blocked.png'), animations: 'disabled' });
    expect(unexpected).toEqual([]);
  } else if (process.env.EXPERIMENT_SCREENSHOTS) {
    async function shot(name) {
      await assertLayout();
      await page.screenshot({ fullPage: true, path: path.join(output, `${name}.png`), animations: 'disabled' });
      if (!name.includes('confirmation') && name !== 'approvals-arm') await page.getByRole('tabpanel').screenshot({ path: path.join(output, `${name}-content.png`), animations: 'disabled' });
    }
    for (const [tab, state, text] of [
      ['library', 'library', 'Synthetic network delay'],
      ['library', 'library-empty', 'No scenarios'],
      ['library', 'library-loading', 'Scenario library: Loading'],
      ['library', 'library-error', 'Scenario library: Failed to load'],
      ['approvals', 'empty', 'Approval queue is empty'],
      ['approvals', 'queue-loading', 'Approval queue: Loading'],
      ['approvals', 'queue-error', 'Approval queue: Failed to load'],
      ['run', 'empty', 'No active run.'],
      ['run', 'run-loading', 'Run status: Loading'],
      ['run', 'run-error', 'Run status: Failed to load'],
      ['run', 'run-active', 'Synthetic UI output only.'],
      ['history', 'empty', 'No experiment runs found'],
      ['history', 'history-row', 'Synthetic result example'],
      ['history', 'history-loading', 'Run history: Loading'],
      ['history', 'history-error', 'Run history: Failed to load'],
    ]) {
      scenario = state;
      await page.goto(`${origin}/experiments?tab=${tab}`);
      await expect(page.getByRole('tab', { name: tab[0].toUpperCase() + tab.slice(1) })).toHaveAttribute('aria-selected', 'true');
      await expect(page.getByText(text, { exact: false }).first()).toBeVisible({ timeout: 15000 });
      await shot(`${tab}-${state}`);
      if (state === 'queue-loading') { releaseQueue(); await expect(page.getByText(/Approval queue is empty/)).toBeVisible(); }
      if (state === 'library-loading') { releaseCatalog(); await expect(page.getByText('Synthetic network delay', { exact: true })).toBeVisible(); }
      if (state === 'history-loading') { releaseHistory(); await expect(page.getByText(/No experiment runs found/)).toBeVisible(); }
      if (state === 'run-loading') { releaseStatus(); await expect(page.getByText('No active run.')).toBeVisible(); }
    }
    scenario = 'empty';
    await page.goto(`${origin}/experiments?tab=approvals`);
    await expect(page.getByText(/Approval queue is empty/)).toBeVisible();
    scenario = 'queue-error';
    await expect(page.getByText(/Approval queue: Showing stale data/)).toBeVisible({ timeout: 15000 });
    await expect(page.locator('time')).toBeVisible();
    await shot('approvals-stale');
    scenario = 'arm-confirmation';
    await page.goto(`${origin}/experiments?tab=approvals`);
    await page.getByTestId('arm-approve-0').click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await expect(page.getByRole('button', { name: 'CONFIRM & INJECT' })).toBeDisabled();
    await expect(page.getByRole('button', { name: 'Abort / Cancel' })).toBeFocused();
    await shot('approvals-arm');
    await page.getByRole('button', { name: 'Abort / Cancel' }).click();
    scenario = 'run-active';
    await page.goto(`${origin}/experiments?tab=run`);
    await page.getByRole('button', { name: 'EMERGENCY HALT' }).click();
    await expect(page.getByRole('button', { name: 'EXECUTE HALT' })).toBeDisabled();
    await shot('run-halt-confirmation');
    await page.getByRole('button', { name: 'Abort / Cancel' }).click();
    scenario = 'empty';
    await page.goto(`${origin}/experiments?tab=run`);
    await page.getByTestId('experiment-create-form').getByRole('button', { name: 'Review direct run' }).click();
    await expect(page.getByRole('alertdialog')).toContainText('Confirm direct execution');
    await expect(page.getByRole('button', { name: 'Confirm & run' })).toBeDisabled();
    await shot('run-direct-confirmation');
    await page.getByRole('button', { name: 'Cancel', exact: true }).click();
    expect(unexpected).toEqual([]);
  } else {
  for (scenario of process.env.CAPTURE_SCREENSHOT_ONLY?.split(',') || ['success', 'refusal', 'error']) {
    await page.goto(`${origin}/telemetry`);
    await expect(page.getByRole('heading', { name: 'Analyze a synthetic lab capture' })).toBeVisible();
    if (process.env.CHECK_PLAIN_WORDING === '1') await expect(page.getByText(/Legacy GUI parity|legacy detail pane|\(legacy GUI\)/)).toHaveCount(0);
    if (scenario === 'success') await page.screenshot({ fullPage: true, path: path.join(output, 'capture-idle.png'), animations: 'disabled' });
    await page.getByLabel('Capture file (JSON, up to 16 MiB)').setInputFiles({ name: 'synthetic.json', mimeType: 'application/json', buffer: Buffer.from('{"schema":"synthetic-ui-only"}') });
    await capture.getByRole('checkbox').check();
    const submit = capture.getByRole('button', { name: 'Analyze capture', exact: true });
    await submit.focus();
    await page.keyboard.press('Tab');
    await page.keyboard.press('Shift+Tab');
    await expect(submit).toBeFocused();
    expect(await submit.evaluate(el => getComputedStyle(el).outlineStyle)).toBe('solid');
    const colors = await submit.evaluate(el => ({ color: getComputedStyle(el).color, background: getComputedStyle(el).backgroundColor }));
    const luminance = color => color.match(/[\d.]+/g).slice(0,3).map(Number).map(x => x / 255).map(x => x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4).reduce((sum, x, i) => sum + x * [.2126,.7152,.0722][i], 0);
    const fg = luminance(colors.color), bg = luminance(colors.background);
    expect((Math.max(fg,bg)+.05)/(Math.min(fg,bg)+.05)).toBeGreaterThanOrEqual(4.5);
    await page.keyboard.press('Enter');
    if (scenario === 'loading') {
      await expect(capture.getByRole('heading', { name: 'Analyzing capture…' })).toBeVisible();
      await page.screenshot({ fullPage: true, path: path.join(output, 'capture-loading.png'), animations: 'disabled' });
      releaseCapture();
      await expect(capture.getByText('Last result', { exact: true })).toBeVisible();
      continue;
    }
    await expect(capture.getByText(scenario === 'success' ? 'Last result' : scenario === 'refusal' ? 'Automatic selection refused' : 'Capture analysis failed', { exact: true })).toBeVisible();
    await expect(capture.getByText('Synthetic lab capture', { exact: true })).toBeVisible();
    if (scenario === 'success' && Number(process.env.SCREENSHOT_STEP || 3) >= 2) {
      await page.getByRole('link', { name: 'Overview', exact: true }).click();
      await page.getByRole('link', { name: 'Analyze', exact: true }).click();
      await expect(capture.getByText('Last result', { exact: true })).toBeVisible();
      await expect(capture.getByText('Synthetic capture result', { exact: true })).toBeVisible();
      await expect(capture.getByText(/From synthetic.json/)).toBeVisible();
      await expect(capture.getByText('Coverage: 98.0%', { exact: true })).toBeVisible();
      await expect(capture.getByTestId('review-summary-line')).toContainText('windows: 60');
      await expect(capture.getByTestId('anomaly-timeline-empty')).toHaveText('No timeline data was returned for this analysis.');
      const download = page.waitForEvent('download');
      await capture.getByTestId('review-export-btn').click();
      const stream = await (await download).createReadStream();
      let body = '';
      for await (const chunk of stream) body += chunk.toString();
      expect(JSON.parse(body).source_capture.filename).toBe('synthetic.json');
      expect(JSON.parse(body).model_decision).toEqual({ bundle_id: 'synthetic-reference',
        reason: 'KEEP_CURRENT', profile: 'synthetic', coverage_ratio: 0.98, unknown_entities: [] });
    }
    await assertLayout();
    if (scenario === 'success') {
      await expect(capture.getByText('Model: synthetic-reference', { exact: true })).toHaveCount(1);
      await expect(capture.getByText('Mode used: Adaptive capture', { exact: true })).toHaveCount(1);
      await page.screenshot({ path: path.join(output, 'capture-success-overview.png'), animations: 'disabled' });
      await capture.getByTestId('review-model-decision').scrollIntoViewIfNeeded();
    }
    if (scenario === 'error' || scenario === 'conflict') await capture.getByRole('button', { name: 'Retry', exact: true }).scrollIntoViewIfNeeded();
    if (scenario === 'refusal') {
      await expect(capture.getByRole('alert')).toHaveCount(1);
      await capture.getByRole('button', { name: 'Run with current model' }).scrollIntoViewIfNeeded();
    }
    await page.screenshot({ fullPage: true, path: path.join(output, `capture-${scenario}.png`), animations: 'disabled' });
    if (scenario === 'refusal' && process.env.CHECK_CURRENT_MODEL === '1') {
      const selectedRequest = page.waitForRequest(request => request.url().endsWith('?analysis_mode=selected'));
      await capture.getByRole('button', { name: 'Run with current model' }).click();
      expect((await selectedRequest).postData()).toBe('{"schema":"synthetic-ui-only"}');
      await expect(capture.getByText('Mode used: Selected model').first()).toBeVisible();
      await expect(capture.getByText('Adaptive selection was refused; no adaptive analysis was run.')).toBeVisible();
      await assertLayout();
      await capture.getByText('Mode used: Selected model', { exact: true }).scrollIntoViewIfNeeded();
      await page.screenshot({ fullPage: true, path: path.join(output, 'capture-current-model.png'), animations: 'disabled' });
      const download = page.waitForEvent('download');
      await capture.getByTestId('review-export-btn').click();
      const stream = await (await download).createReadStream();
      let body = '';
      for await (const chunk of stream) body += chunk.toString();
      expect(JSON.parse(body).analysis_mode).toBe('selected');
    }
  }
  if (!process.env.CAPTURE_SCREENSHOT_ONLY || process.env.ANALYZE_ONLY) {
  scenario = 'empty';
  await page.goto(`${origin}/experiments?tab=approvals`);
  await expect(page.getByText(/Approval queue is empty/)).toBeVisible();
  await page.getByText(/Approval queue is empty/).scrollIntoViewIfNeeded();
  await page.screenshot({ fullPage: true, path: path.join(output, 'queue-empty.png'), animations: 'disabled' });
  if (Number(process.env.SCREENSHOT_STEP || 3) >= 5) {
    await page.goto(`${origin}/telemetry`);
    await page.getByText('Live tools (advanced)', { exact: true }).click();
    await expect(page.getByRole('combobox', { name: 'Execution profile', exact: true })).toBeVisible();
    await page.getByTestId('advisor-target-banner').scrollIntoViewIfNeeded();
    await page.screenshot({ fullPage: true, path: path.join(output, 'execution-profile.png'), animations: 'disabled' });
  }
  if (Number(process.env.SCREENSHOT_STEP || 3) >= 3) {
    for (scenario of ['queue-error', 'queue-loading']) {
      await page.goto(`${origin}/experiments?tab=approvals`);
      const feedback = page.getByText(scenario === 'queue-error' ? /Approval queue: Failed to load/ : /Approval queue: Loading/);
      await expect(feedback).toBeVisible({ timeout: 15000 });
      await feedback.scrollIntoViewIfNeeded();
      await page.screenshot({ fullPage: true, path: path.join(output, `${scenario}.png`), animations: 'disabled' });
      if (scenario === 'queue-loading') releaseQueue();
    }
  }
  scenario = 'empty';
  await page.goto(`${origin}/experiments?tab=approvals`);
  await expect(page.getByText(/Approval queue is empty/)).toBeVisible();
  scenario = 'queue-error';
  await expect(page.getByText(/Approval queue: Showing stale data/)).toBeVisible({ timeout: 15000 });
  await page.screenshot({ fullPage: true, path: path.join(output, 'queue-stale.png'), animations: 'disabled' });
  scenario = 'arm-confirmation';
  await page.goto(`${origin}/experiments?tab=approvals`);
  await page.getByTestId('arm-approve-0').click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Abort / Cancel' })).toBeFocused();
  await page.screenshot({ path: path.join(output, 'arm-confirmation.png'), animations: 'disabled' });
  await page.getByRole('button', { name: 'Abort / Cancel' }).click();
  if (!process.env.ANALYZE_ONLY) {
  for (scenario of ['empty', 'dashboard-error']) {
    await page.goto(origin);
    await expect(page.getByRole('heading', { name: 'OPERATIONS DASHBOARD' })).toBeVisible();
    if (Number(process.env.SCREENSHOT_STEP || 3) >= 5) await expect(page.getByRole('combobox', { name: 'View filter', exact: true })).toBeVisible();
    if (scenario === 'dashboard-error') await expect(page.getByText(/Synthetic status unavailable/)).toBeVisible({ timeout: 15000 });
    await page.screenshot({ fullPage: true, path: path.join(output, `dashboard-${scenario}.png`), animations: 'disabled' });
    // Dashboard error state is introduced in step 3.
    if (scenario === 'empty' && Number(process.env.SCREENSHOT_STEP || 3) < 3) break;
    if (scenario === 'empty') {
      scenario = 'dashboard-error';
      await expect(page.getByText(/FSM status: Showing stale data/)).toBeVisible({ timeout: 15000 });
      await page.screenshot({ fullPage: true, path: path.join(output, 'dashboard-stale.png'), animations: 'disabled' });
    }
  }
  expect(unexpected).toEqual([]);
  if (Number(process.env.SCREENSHOT_STEP || 3) >= 4) {
    scenario = 'empty';
    await page.goto(`${origin}/audit`);
    await expect(page.getByRole('link', { name: 'Audit', exact: true })).toBeVisible();
    await expect(page.getByText(/No audit records matching current filters/)).toBeVisible();
    await page.screenshot({ fullPage: true, path: path.join(output, 'audit-empty.png'), animations: 'disabled' });
    expect(unexpected).toEqual([]);
  }
  }
  }
  expect(unexpected).toEqual([]);
  }
  console.log(`Synthetic screenshots saved to ${output}; no backend calls allowed.`);
} finally {
  await browser?.close();
  await server.close();
  if (!envDir.startsWith(path.join(tmpdir(), 'chaosgen-synthetic-ui-'))) throw new Error('Unexpected temporary directory');
  await rm(envDir, { recursive: true, force: true });
}
