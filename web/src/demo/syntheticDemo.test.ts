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
  await api.queueCatalog('Synthetic blocked scenario');
  expect((await api.getPending()).pending[0].arm_allowed).toBe(false);
  await expect(api.analyzeCapture(file)).rejects.toMatchObject({ status: 409 });
  await expect(api.approvePending(0, 'd'.repeat(64))).rejects.toMatchObject({ status: 403 });
  await expect(api.halt()).rejects.toMatchObject({ status: 403 });
  expect(fetch).not.toHaveBeenCalled();
});
