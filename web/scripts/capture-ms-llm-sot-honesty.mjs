/**
 * MS-LLM Slice 2 screenshot bar (operator-visible honesty).
 *
 * Requires live web + API with settings llm_provider=openai already saved
 * (or use the UI to select OpenAI before capture).
 *
 *   WEB_BASE_URL=http://127.0.0.1:5173 node scripts/capture-ms-llm-sot-honesty.mjs
 *
 * Writes PNGs under scratch/ms-llm-sot/ and refuses if Telemetry still shows a
 * local LLM <select> or DeepSeek.
 */
import { chromium } from 'playwright';
import path from 'path';
import fs from 'fs';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const outDir = path.resolve(__dirname, '../../scratch/ms-llm-sot');
const base = process.env.WEB_BASE_URL || 'http://127.0.0.1:5173';

fs.mkdirSync(outDir, { recursive: true });

const browser = await chromium.launch({ headless: true });
const context = await browser.newContext({ viewport: { width: 1400, height: 1000 } });
const page = await context.newPage();

await page.goto(`${base}/settings`, { waitUntil: 'networkidle', timeout: 60000 });
const aiRail = page.getByRole('button', { name: /^ai$/i });
await aiRail.click();
await page.getByTestId('settings-ai-rail').waitFor({ timeout: 15000 });

const provider = page.getByLabelText(/LLM Provider/i);
await provider.selectOption('openai');
await page.getByRole('button', { name: /SAVE CONFIGURATION/i }).click();
await page.waitForTimeout(800);

const settingsShot = path.join(outDir, 'settings_ai_openai.png');
await page.screenshot({ path: settingsShot, fullPage: true });

await page.goto(`${base}/telemetry`, { waitUntil: 'networkidle', timeout: 60000 });
const llm = page.getByTestId('telemetry-active-llm');
await llm.waitFor({ timeout: 15000 });
const llmText = (await llm.innerText()).replace(/\s+/g, ' ');
if (await llm.locator('select').count()) {
  throw new Error('Telemetry still has LLM <select> — dual SOT not closed');
}
if (/deepseek/i.test(llmText)) {
  throw new Error('DeepSeek still visible on Telemetry');
}
if (!/openai/i.test(llmText)) {
  throw new Error(`Telemetry read-only LLM does not show openai: "${llmText}"`);
}

const telemetryShot = path.join(outDir, 'telemetry_readonly_openai.png');
await page.screenshot({ path: telemetryShot, fullPage: true });

console.log('MS-LLM SOT honesty screenshots OK');
console.log('  settings:', settingsShot);
console.log('  telemetry:', telemetryShot);
console.log('  telemetry LLM bar:', llmText);

await browser.close();
