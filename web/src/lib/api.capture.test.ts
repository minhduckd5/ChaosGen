import { afterEach, expect, it, vi } from 'vitest';
import { api, setStoredGatewaySecret, setStoredOperator } from './api';

afterEach(() => { vi.unstubAllGlobals(); localStorage.clear(); sessionStorage.clear(); });

it.each(['', 'stale', undefined])('refuses approval without a valid content fingerprint before any network request: %s', async id => {
  const fetch = vi.fn();
  vi.stubGlobal('fetch', fetch);
  await expect(api.approveScript(0, id as string)).rejects.toThrow('Approval requires the current scenario fingerprint');
  await expect(api.armPending(0, id as string)).rejects.toThrow('Arm requires the current scenario fingerprint');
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

it('uploads an evidence envelope with independent observation and baseline inputs', async () => {
  const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ analysis_mode: 'evidence' }) });
  vi.stubGlobal('fetch', fetchMock);
  const observed = new File(['{"window":"current"}'], 'observed.json');
  const baseline = new File(['{"window":"earlier"}'], 'baseline.json');
  await api.analyzeEvidence([observed], [baseline], false);
  const [path, options] = fetchMock.mock.calls[0];
  const body = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = reject;
    reader.readAsText(options.body);
  });
  expect(path).toBe('/v1/telemetry/analyze-capture?analysis_mode=evidence&inspect_model=false');
  expect(options.headers.get('X-Capture-Provenance')).toBe('synthetic-lab-aggregates');
  expect(JSON.parse(body)).toEqual({ observations: [{ window: 'current' }], baseline: [{ window: 'earlier' }] });
});

it('adds optional entry-point evidence to the evidence envelope only when supplied', async () => {
  const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ analysis_mode: 'evidence' }) });
  vi.stubGlobal('fetch', fetchMock);
  const observed = new File(['{"window":"current"}'], 'observed.json');
  const http = new File(['{"entry":"now"}'], 'http.json');
  const earlier = [new File(['{"entry":"a"}'], 'a.json'), new File(['{"entry":"b"}'], 'b.json')];
  await api.analyzeEvidence([observed], [], false, { observation: http, baseline: earlier });
  const read = (blob: Blob) => new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = reject;
    reader.readAsText(blob);
  });
  expect(JSON.parse(await read(fetchMock.mock.calls[0][1].body))).toEqual({
    observations: [{ window: 'current' }], baseline: [], http: { entry: 'now' },
    http_baseline: [{ entry: 'a' }, { entry: 'b' }],
  });
});

it('names the failed checks of an object error detail instead of [object Object]', async () => {
  const { api } = await import('./api');
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: { message: 'The scenario does not pass its checks.',
    checks: [{ where: 'stage 1 step 1', check: 'fault_allowed', status: 'fail', detail: 'kill is not allowed on backend-host' },
      { where: 'scenario', check: 'name', status: 'pass', detail: 'ok' }] } }), { status: 422 })));
  await expect(api.approveHostProposal('x')).rejects.toThrow(
    'The scenario does not pass its checks. stage 1 step 1 · fault_allowed: kill is not allowed on backend-host');
});
