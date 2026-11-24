import { defineConfig, devices } from '@playwright/test';
import path from 'path';
import { fileURLToPath } from 'url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

/**
 * Stage 4 — honesty project uses retries: 0 (no flake-hide).
 * Existing hitl-flow keeps default retries.
 */
export default defineConfig({
  testDir: './e2e',
  timeout: 45_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  workers: 1,
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: process.env.WEB_BASE_URL || 'http://127.0.0.1:8765',
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      testIgnore: /honesty\.spec\.ts/,
      retries: process.env.CI ? 2 : 0,
      use: { ...devices['Desktop Chrome'] },
    },
    {
      name: 'honesty',
      testMatch: /honesty\.spec\.ts/,
      retries: 0,
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: {
    command:
      'python -m uvicorn chaosgen.api.app:create_app --factory --host 127.0.0.1 --port 8765',
    cwd: path.join(__dirname, '..'),
    url: 'http://127.0.0.1:8765/health',
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
    env: {
      ...process.env,
      // Stage 4 gateway rule: UNSET secret so mutating tests are not 401 noise
      CHAOSGEN_GATEWAY_SECRET: '',
      CHAOSGEN_CHAT_STUB: '1',
    },
  },
});
