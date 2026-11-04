// Talks to the real isolated API; responses are never fabricated or intercepted.
import { chromium, expect } from '@playwright/test';

const origin = new URL(process.argv[2]).origin;
if (new URL(origin).hostname !== '127.0.0.1') throw new Error('Loopback smoke server required');
const responses = {};
for (const path of ['/health', '/v1/status', '/v1/settings', '/v1/telemetry/ready', '/v1/pending', '/v1/experiments/history', '/v1/verdict/last', '/v1/telemetry/analyze-capture', '/v1/pending/0/approve', '/v1/experiments/run', '/v1/halt']) {
  const response = await fetch(origin + path);
  const type = response.headers.get('content-type') || '';
  responses[path] = { status: response.status, type, body: type.includes('application/json') ? await response.json() : 'SPA HTML fallback' };
}
expect(responses['/health'].body.status).toBe('ok');
expect(responses['/v1/status'].status).toBe(200);
expect(responses['/v1/status'].body.state).toBe('idle');
expect(responses['/v1/pending'].body.count).toBe(0);
expect(responses['/v1/pending'].body.active_infra_id).toBeNull();
expect(responses['/v1/settings'].body.settings.anomaly.default_model_path).toBeFalsy();
expect(responses['/v1/experiments/history'].body.runs).toEqual([]);
expect(responses['/v1/telemetry/ready'].body).toEqual({ ready: false, prometheus_configured: false, loki_configured: false });
expect(responses['/v1/verdict/last'].status).toBe(404);
expect(responses['/v1/telemetry/analyze-capture'].body).toBe('SPA HTML fallback');
for (const path of ['/v1/pending/0/approve', '/v1/experiments/run', '/v1/halt']) expect(responses[path].status).toBe(405);
const browser = await chromium.launch({ headless: true });
const blocked = [];
try {
  const context = await browser.newContext({ serviceWorkers: 'block' });
  await context.route('**/*', route => {
    const request = route.request();
    if (new URL(request.url()).origin !== origin || request.method() !== 'GET') {
      blocked.push(`${request.method()} ${new URL(request.url()).pathname}`);
      return route.abort();
    }
    return route.continue();
  });
  const page = await context.newPage();
  await page.goto(origin);
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
  await expect(page.getByTestId('sse-status-indicator')).toContainText('Events: live');
  await expect(page.getByText('No chaos outcome yet.', { exact: true })).toBeVisible();
  await expect(page.getByTestId('kpi-pass')).toHaveText('0');
  await page.goto(`${origin}/evaluation`);
  await expect(page).toHaveURL(`${origin}/#operational-verdict`);
  await page.goto(`${origin}/experiments?tab=history`);
  await expect(page.getByText(/No experiment runs found/)).toBeVisible();
  await page.goto(`${origin}/experiments?tab=approvals`);
  await expect(page.getByText(/Approval queue is empty/)).toBeVisible();
  expect(blocked.filter(request => !request.startsWith('GET ')).every(request => request === 'POST /v1/telemetry/check')).toBe(true);
  console.log(JSON.stringify({ http: Object.fromEntries(Object.entries(responses).map(([path, value]) => [path, { status: value.status, type: value.type }])), browser: 'Overview, Evaluation redirect, live SSE top bar, empty History and Approvals passed',
    blocked_browser_requests: blocked, execution_requests_sent: 0, screenshots: false }, null, 2));
} finally {
  await browser.close();
}
