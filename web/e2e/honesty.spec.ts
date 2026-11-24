import { test, expect, APIRequestContext, Page } from '@playwright/test';

/**
 * Stage 4 — SRE Honesty Rehearsal Matrix
 * Mock UI (S1–S3) + live contract (S1b FSM 409, S3b blast 422) + S4–S6.
 * Honesty project: retries=0 (see playwright.config.ts).
 */

const SAFE_EXPERIMENT = {
  name: 'honesty-safe-direct',
  target: { type: 'service', name: 'frontend', namespace: 'default' },
  faults: [{ fault_type: 'process_kill', duration: '10s' }],
  rollback: true,
};

const BLAST_EXPERIMENT = {
  name: 'honesty-blast-unsafe',
  target: { type: 'service', name: 'coredns', namespace: 'kube-system' },
  faults: [{ fault_type: 'process_kill', duration: '10s' }],
  rollback: true,
};

async function openDirectHatch(page: Page) {
  await page.goto('/experiments');
  await page.getByRole('button', { name: /Operator Hatch/i }).click();
  await expect(page.getByTestId('direct-hatch-json')).toBeVisible();
}

async function submitHatchJson(page: Page, payload: unknown) {
  await page.getByTestId('direct-hatch-json').fill(JSON.stringify(payload, null, 2));
  await page.getByTestId('direct-hatch-execute').click();
}

async function apiQueueCatalog(request: APIRequestContext) {
  const catalog = await request.get('/v1/catalog');
  expect(catalog.ok()).toBeTruthy();
  const body = await catalog.json();
  const name = body.scenarios?.[0]?.name as string;
  expect(name).toBeTruthy();
  const q = await request.post(
    `/v1/catalog/${encodeURIComponent(name)}/queue?force=true`,
    { headers: { 'X-Operator-Name': 'honesty-sre' } }
  );
  expect(q.ok()).toBeTruthy();
  return name;
}

async function apiRejectAll(request: APIRequestContext) {
  await request.post('/v1/pending/reject-all', {
    headers: { 'X-Operator-Name': 'honesty-sre' },
  });
}

test.describe('SRE Honesty & Edge-Case Rehearsal Matrix', () => {
  test.beforeEach(async ({ request }) => {
    await apiRejectAll(request);
  });

  test('S1 mock: FSM 409 UI surfaces real-shaped detail', async ({ page }) => {
    await page.route('**/v1/experiments/run', async (route) => {
      await route.fulfill({
        status: 409,
        contentType: 'application/json',
        body: JSON.stringify({
          detail:
            "Cannot run experiment: orchestrator is not idle (current state: 'verifying')",
        }),
      });
    });

    await openDirectHatch(page);
    await submitHatchJson(page, SAFE_EXPERIMENT);

    const banner = page.getByTestId('error-banner');
    await expect(banner).toBeVisible();
    await expect(banner).toContainText('not idle');
  });

  test('S2 mock: concurrent approval race 409', async ({ page }) => {
    await page.route('**/v1/pending', async (route) => {
      if (route.request().method() !== 'GET') {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          state: 'pending_approval',
          count: 1,
          pending: [
            {
              name: 'race-scenario',
              target: 'payment',
              namespace: 'default',
              fault_types: ['network_delay'],
              origin: 'catalog',
              confidence: 0.9,
              hypothesis: 'race fixture',
              sci_score: null,
              consumed: false,
            },
          ],
        }),
      });
    });

    await page.route('**/v1/pending/*/approve', async (route) => {
      await route.fulfill({
        status: 409,
        contentType: 'application/json',
        body: JSON.stringify({
          detail: 'Conflict: Scenario at index 0 has already been resolved by operator Alice.',
        }),
      });
    });

    await page.goto('/telemetry');
    await page.getByRole('button', { name: /Arm & Approve/i }).first().click();
    await page.getByLabel(/I verify the blast radius/i).check();
    await page.getByRole('button', { name: /CONFIRM & INJECT/i }).click();

    await expect(page.getByTestId('error-banner')).toBeVisible();
    await expect(page.getByText(/already been resolved/i)).toBeVisible();
  });

  test('S3 mock: blast radius 422 UI', async ({ page }) => {
    await page.route('**/v1/experiments/run', async (route) => {
      await route.fulfill({
        status: 422,
        contentType: 'application/json',
        body: JSON.stringify({
          detail: 'Blast radius validation failed: namespace kube-system is blocked',
        }),
      });
    });

    await openDirectHatch(page);
    await submitHatchJson(page, BLAST_EXPERIMENT);

    const alert = page.getByTestId('blast-radius-alert');
    await expect(alert).toBeVisible();
    await expect(alert).toContainText('Blast radius validation failed');
  });

  test('S1b live: real FSM 409 when pending_approval (not idle)', async ({
    page,
    request,
  }) => {
    await apiQueueCatalog(request);
    const status = await request.get('/v1/status');
    const st = await status.json();
    expect(st.state).not.toBe('idle');

    await openDirectHatch(page);
    await submitHatchJson(page, SAFE_EXPERIMENT);

    const banner = page.getByTestId('error-banner');
    await expect(banner).toBeVisible();
    await expect(banner).toContainText('not idle');

    // Contract probe (unmocked API)
    const probe = await request.post('/v1/experiments/run', {
      data: SAFE_EXPERIMENT,
      headers: { 'X-Operator-Name': 'honesty-sre', 'Content-Type': 'application/json' },
    });
    expect(probe.status()).toBe(409);
    const detail = (await probe.json()).detail as string;
    expect(detail.toLowerCase()).toContain('not idle');
  });

  test('S3b live: real blast-radius 422 for kube-system', async ({ page, request }) => {
    await apiRejectAll(request);
    const status = await request.get('/v1/status');
    expect((await status.json()).state).toBe('idle');

    await openDirectHatch(page);
    await submitHatchJson(page, BLAST_EXPERIMENT);

    const alert = page.getByTestId('blast-radius-alert');
    await expect(alert).toBeVisible();
    await expect(alert).toContainText('Blast radius validation failed');

    const probe = await request.post('/v1/experiments/run', {
      data: BLAST_EXPERIMENT,
      headers: { 'X-Operator-Name': 'honesty-sre', 'Content-Type': 'application/json' },
    });
    expect(probe.status()).toBe(422);
    const detail = (await probe.json()).detail as string;
    expect(detail).toContain('Blast radius validation failed');
  });

  test('S4: SSE reconnect LIVE → RECONNECTING → LIVE', async ({ page }) => {
    await page.goto('/');
    const ind = page.getByTestId('sse-status-indicator');
    await expect(ind).toContainText('LIVE', { timeout: 15_000 });

    await page.context().setOffline(true);
    await expect(ind).toContainText('RECONNECTING', { timeout: 15_000 });

    await page.context().setOffline(false);
    await expect(ind).toContainText('LIVE', { timeout: 15_000 });
  });

  test('S5: browser operator identity persistence (localStorage, not server settings)', async ({
    page,
  }) => {
    await page.goto('/settings');
    const op = page.getByTestId('operator-name-input');
    await op.fill('lead-sre-charlie');
    await page.getByRole('button', { name: /Save Browser Credentials/i }).click();
    await page.reload();
    await expect(page.getByTestId('operator-name-input')).toHaveValue('lead-sre-charlie');
  });

  test('S6 ZDE: ActionCard has Queue to HITL only (no Execute/Approve)', async ({
    page,
  }) => {
    await page.route('**/v1/chat', async (route) => {
      if (route.request().method() !== 'POST') {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          message: {
            role: 'assistant',
            content: 'Suggested network delay on payment (suggestion-only).',
          },
          action_cards: [
            {
              card_id: 'zde-1',
              title: 'Payment network delay',
              fault_type: 'network_delay',
              target: 'payment',
              duration: '30s',
              parameters: {},
              rationale: 'ZDE fixture',
              confidence: 0.9,
              raw_ucal_yaml: 'fault_type: network_delay\ntarget: payment\n',
              namespace: 'default',
            },
          ],
          stubbed: true,
        }),
      });
    });

    await page.goto('/');
    await page.getByTestId('copilot-toggle').click();
    await expect(page.getByTestId('ai-chat-drawer')).toBeVisible();
    await page.getByPlaceholder(/Describe anomaly/i).fill('Suggest a fault for payment');
    await page.getByRole('button', { name: /^Send$/i }).click();

    const card = page.getByTestId('action-card');
    await expect(card).toBeVisible();
    await expect(page.getByTestId('queue-to-hitl')).toBeVisible();

    // Zero Direct Execution — these must NOT appear on the Action Card surface
    await expect(card.getByRole('button', { name: /Execute/i })).toHaveCount(0);
    await expect(card.getByRole('button', { name: /Approve/i })).toHaveCount(0);
    await expect(card.getByRole('button', { name: /Arm Injection/i })).toHaveCount(0);
  });
});
