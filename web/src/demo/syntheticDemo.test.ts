import { afterEach, expect, it, vi } from 'vitest';

afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); vi.resetModules(); });

it('explicit demo flag keeps capture, staging and refused execution entirely off the network', async () => {
  vi.stubEnv('VITE_CHAOSGEN_SYNTHETIC_DEMO', '1');
  vi.resetModules();
  const fetch = vi.fn(() => { throw new Error('Network must not be used'); });
  vi.stubGlobal('fetch', fetch);
  const { api } = await import('../lib/api');
  const file = { size: 100, text: async () => JSON.stringify({ schema: 'chaosgen-synthetic-ui-capture/1' }) } as File;
  const result = await api.analyzeCapture(file);
  expect(result.review?.summary.source_label).toContain('no real model');
  expect(result.candidate_details?.selection?.bundle_id).toBe('synthetic-demo-reference');
  const refusal = { size: 100, text: async () => JSON.stringify({ schema: 'chaosgen-synthetic-ui-capture/1', outcome: 'refusal' }) } as File;
  await expect(api.analyzeCapture(refusal)).rejects.toMatchObject({ status: 422 });
  expect((await api.analyzeCapture(refusal, 'selected')).analysis_mode).toBe('selected');
  const error = { size: 100, text: async () => JSON.stringify({ schema: 'chaosgen-synthetic-ui-capture/1', outcome: 'error' }) } as File;
  await expect(api.analyzeCapture(error)).rejects.toMatchObject({ status: 503 });
  const live = await api.analyzeTelemetry({ lookback_hours: 1, generate_scenarios: true });
  expect(live.live_model_decision).toMatchObject({ mode: 'Synthetic adaptive selection',
    model: 'synthetic-demo-candidate', reason: expect.stringContaining('87.5% versus 75%') });
  expect(live.generated_experiments_count).toBe(0);
  const { reviewWithModelDecision } = await import('../lib/analyzeTelemetryJob');
  expect(reviewWithModelDecision(live)?.live_model_decision).toEqual(live.live_model_decision);
  expect(reviewWithModelDecision({ ...live, live_model_decision: undefined, synthetic_demo: false,
    review: { ...live.review!, summary: { ...live.review!.summary, model_effective: 'dynamic_fit' } } },
    '0 of 26 models qualify')?.live_model_decision).toMatchObject({ mode: 'Fit on this run', model: null,
    catalog: '0 of 26 models qualify' });
  await api.queueCatalog('Synthetic blocked scenario');
  expect((await api.getPending()).pending[0].arm_allowed).toBe(false);
  expect((await api.analyzeCapture(file)).analyzed).toBe(true); // a waiting queue does not block analysis
  await expect(api.approveScript(0, 'd'.repeat(64))).rejects.toMatchObject({ status: 403 });
  await expect(api.armPending(0, 'd'.repeat(64))).rejects.toMatchObject({ status: 403 });
  await expect(api.halt()).rejects.toMatchObject({ status: 403 });
  expect(fetch).not.toHaveBeenCalled();
});
