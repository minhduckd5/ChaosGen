/**
 * MS-D3a evidence: Dashboard with 2+ same-type named profiles; legacy selected.
 * Refuses All / single-profile-only captures.
 *
 *   WEB_BASE_URL=http://127.0.0.1:5173 node scripts/capture-ms-d3a-dashboard.mjs
 */
import { chromium } from 'playwright';
import path from 'path';
import fs from 'fs';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const outDir = path.resolve(__dirname, '../../scratch/ms-d3a');
const out = path.join(outDir, 'dashboard_two_k8s_profiles_legacy.png');
const base = process.env.WEB_BASE_URL || 'http://127.0.0.1:5173';

fs.mkdirSync(outDir, { recursive: true });

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 1400, height: 1200 } });
await page.goto(`${base}/`, { waitUntil: 'networkidle', timeout: 60000 });

const dashLink = page.getByRole('link', { name: /dashboard/i });
if ((await dashLink.count()) > 0) {
  await dashLink.first().click();
  await page.waitForLoadState('networkidle');
}

const select = page.getByTestId('connected-env-select');
await select.waitFor({ timeout: 30000 });
await page.waitForFunction(() => {
  const el = document.querySelector('[data-testid="connected-env-select"]');
  return el && Array.from(el.options).filter((o) => o.value && o.value !== 'all').length >= 2;
}, null, { timeout: 45000 });

const options = await select.locator('option').evaluateAll((opts) =>
  opts
    .map((o) => ({ value: o.value, label: o.textContent || '' }))
    .filter((o) => o.value && o.value !== 'all')
);

const legacy =
  options.find((o) => /boutique|legacy/i.test(o.label)) ||
  options.find((o) => o.value.startsWith('connect-kubernetes:')) ||
  options[0];

await page.evaluate((id) => {
  sessionStorage.setItem('chaosgen.activeConnectedEnvId', id);
}, legacy.value);
await select.selectOption(legacy.value);
await select.dispatchEvent('change');
await page.waitForTimeout(800);

for (let i = 0; i < 5; i++) {
  if ((await select.inputValue()) === legacy.value) break;
  await page.evaluate((id) => sessionStorage.setItem('chaosgen.activeConnectedEnvId', id), legacy.value);
  await select.selectOption(legacy.value);
  await select.dispatchEvent('change');
  await page.waitForTimeout(400);
}

const selectedValue = await select.inputValue();
const selectedLabel = await select.locator('option:checked').textContent();
const kpiText = (await page.getByTestId('ops-kpis').innerText()).replace(/\s+/g, ' ');
const g2Hits = await page.locator('text=/G2=A serial FSM unchanged/i').count();
const optionCount = options.length;

if (selectedValue === 'all' || optionCount < 2) {
  await page.screenshot({ path: path.join(outDir, 'REJECTED.png'), fullPage: true });
  throw new Error(`Need 2+ profiles and non-All selection; got options=${optionCount} selected=${selectedValue}`);
}

await page.screenshot({ path: out, fullPage: true });
console.log('WROTE', out);
console.log('OPTIONS', optionCount, options.map((o) => o.label.trim()));
console.log('SELECTED', selectedValue);
console.log('SELECTED_LABEL', (selectedLabel || '').trim());
console.log('G2_COPY_HITS', g2Hits);
console.log('KPI_TEXT', kpiText.slice(0, 280));
const alias = page.getByTestId('legacy-infra-alias-note');
console.log('ALIAS_NOTE', (await alias.count()) > 0 ? await alias.innerText() : 'none');
await browser.close();
