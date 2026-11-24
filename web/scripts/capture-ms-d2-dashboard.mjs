/**
 * MS-D2 evidence: Dashboard with a concrete env selected (never All).
 * Asserts UI state before writing PNG — refuse to ship an All screenshot.
 *
 *   WEB_BASE_URL=http://127.0.0.1:5173 node scripts/capture-ms-d2-dashboard.mjs
 */
import { chromium } from 'playwright';
import path from 'path';
import fs from 'fs';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const outDir = path.resolve(__dirname, '../../scratch/ms-d2');
const out = path.join(outDir, 'dashboard_env_filter_k8s.png');
const outLegacyAlias = path.join(outDir, 'dashboard_env_filter.png');
const base = process.env.WEB_BASE_URL || 'http://127.0.0.1:5173';

fs.mkdirSync(outDir, { recursive: true });

const browser = await chromium.launch({ headless: true });
const context = await browser.newContext({ viewport: { width: 1400, height: 1200 } });
const page = await context.newPage();

await page.goto(`${base}/`, { waitUntil: 'networkidle', timeout: 60000 });

const dashLink = page.getByRole('link', { name: /dashboard/i });
if ((await dashLink.count()) > 0) {
  await dashLink.first().click();
  await page.waitForLoadState('networkidle');
}

const select = page.getByTestId('connected-env-select');
await select.waitFor({ timeout: 30000 });

// Wait until Connect-backed options exist (settings settled) — not only All.
await page.waitForFunction(() => {
  const el = document.querySelector('[data-testid="connected-env-select"]');
  if (!el) return false;
  return Array.from(el.options).some((o) => o.value && o.value !== 'all');
}, null, { timeout: 30000 });

const concrete = await select.locator('option').evaluateAll((opts) =>
  opts
    .map((o) => ({ value: o.value, label: o.textContent || '' }))
    .filter((o) => o.value && o.value !== 'all')
);
if (!concrete.length) {
  throw new Error('No non-All connected env option — cannot evidence D2 filter UI');
}
const pick = concrete.find((o) => o.value === 'connect-kubernetes') || concrete[0];

// Prefer React onChange path: set sessionStorage then selectOption + dispatch change.
await page.evaluate((id) => {
  sessionStorage.setItem('chaosgen.activeConnectedEnvId', id);
}, pick.value);
await select.selectOption(pick.value);
await select.dispatchEvent('change');
await page.waitForTimeout(500);

// If InfraContext effect raced back to All, force again after settle.
for (let i = 0; i < 5; i++) {
  const current = await select.inputValue();
  if (current === pick.value) break;
  await page.evaluate((id) => {
    sessionStorage.setItem('chaosgen.activeConnectedEnvId', id);
  }, pick.value);
  await select.selectOption(pick.value);
  await select.dispatchEvent('change');
  await page.waitForTimeout(400);
}

const selectedValue = await select.inputValue();
const selectedLabel = await select.locator('option:checked').textContent();
const kpiText = (await page.getByTestId('ops-kpis').innerText()).replace(/\s+/g, ' ');
const recentHeader = await page.locator('text=/Recent runs/i').locator('..').innerText().catch(() => '');
const g2Hits = await page.locator('text=/G2=A serial FSM unchanged/i').count();

const scopeLooksAll =
  /scope:\s*all connected/i.test(kpiText) ||
  selectedValue === 'all' ||
  /all connected environments/i.test(selectedLabel || '');

if (scopeLooksAll || selectedValue !== pick.value) {
  console.error('REFUSING_SCREENSHOT_ALL_STATE', {
    selectedValue,
    selectedLabel,
    kpiText: kpiText.slice(0, 200),
    wanted: pick.value,
  });
  await page.screenshot({ path: path.join(outDir, 'dashboard_env_filter_REJECTED_all.png'), fullPage: true });
  throw new Error(
    `Capture would write All-state screenshot (selected=${selectedValue}). Wanted ${pick.value}.`
  );
}

if (!/k8s:\/\//i.test(kpiText) && pick.value === 'connect-kubernetes') {
  // Allow docker/broker labels if that was the only concrete env
  if (!new RegExp(pick.value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'i').test(kpiText) &&
      !/scope:/i.test(kpiText)) {
    throw new Error(`KPI scope line missing env marker: ${kpiText.slice(0, 180)}`);
  }
}

await page.screenshot({ path: out, fullPage: true });
fs.copyFileSync(out, outLegacyAlias);

console.log('WROTE', out);
console.log('ALSO', outLegacyAlias);
console.log('SELECTED', selectedValue);
console.log('SELECTED_LABEL', (selectedLabel || '').trim());
console.log('G2_COPY_HITS', g2Hits);
console.log('KPI_TEXT', kpiText.slice(0, 280));
console.log('RECENT_SNIP', recentHeader.replace(/\s+/g, ' ').slice(0, 160));

await browser.close();
