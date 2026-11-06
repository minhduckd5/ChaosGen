import { afterEach, expect, it, vi } from 'vitest';
import { api, setStoredGatewaySecret, setStoredOperator } from './api';

afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); sessionStorage.clear(); });

it.each(['', 'stale', undefined])('refuses approval without a valid content fingerprint before any network request: %s', async id => {
  const fetch = vi.fn();
  vi.stubGlobal('fetch', fetch);
  await expect(api.approvePending(0, id as string)).rejects.toThrow('Approval requires the current scenario fingerprint');
  expect(fetch).not.toHaveBeenCalled();
});

it('uploads the file bytes with existing operator/gateway headers and declared provenance', async () => {
  const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ analyzed: true }) });
  vi.stubGlobal('fetch', fetchMock);
  setStoredOperator('synthetic-operator');
  setStoredGatewaySecret('synthetic-secret');
  const file = new File(['{"schema":"lab-candidate-numeric-capture/1"}'], 'synthetic.json', { type: 'application/json' });
  await api.analyzeCapture(file);
  const [path, options] = fetchMock.mock.calls[0];
  expect(path).toBe('/v1/telemetry/analyze-capture');
  expect(options.body).toBe(file);
  expect(options.headers.get('X-Operator-Name')).toBe('synthetic-operator');
  expect(options.headers.get('X-Gateway-Secret')).toBe('synthetic-secret');
  expect(options.headers.get('X-Capture-Provenance')).toBe('synthetic-lab-aggregates');
  expect(options.headers.get('Content-Type')).toBe('application/json');
});

it('explicitly requests selected mode without changing the capture bytes', async () => {
  const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ analyzed: true }) });
  vi.stubGlobal('fetch', fetchMock);
  const file = new File(['{}'], 'synthetic.json', { type: 'application/json' });
  await api.analyzeCapture(file, 'selected');
  expect(fetchMock.mock.calls[0][0]).toBe('/v1/telemetry/analyze-capture?analysis_mode=selected');
  expect(fetchMock.mock.calls[0][1].body).toBe(file);
});
