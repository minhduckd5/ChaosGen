/** UI-only fixtures. No model loading, backend requests, storage writes or fault execution. */
export const SYNTHETIC_DEMO = import.meta.env.VITE_CHAOSGEN_SYNTHETIC_DEMO === '1';

export const syntheticRegistry = Object.freeze({ schema: 'chaosgen-synthetic-ui-registry/1',
  synthetic: true, bundles: Object.freeze([
    Object.freeze({ id: 'synthetic-demo-reference', profile: 'synthetic-ui', coverage: 0.98, recall: 0.75 }),
    Object.freeze({ id: 'synthetic-demo-candidate', profile: 'synthetic-ui', coverage: 0.98, recall: 0.875 }),
  ]) });

let pending: Array<Record<string, unknown>> = [];

function fail(message: string, status: number): never {
  throw Object.assign(new Error(message), { status });
}

export async function syntheticDemoRequest<T>(path: string, options: RequestInit = {}): Promise<T> {
  const url = new URL(path, 'https://synthetic.invalid');
  const route = url.pathname;
  const method = options.method || 'GET';
  let value: unknown;
  const live = route === '/v1/telemetry/analyze';
  if ((live || route === '/v1/telemetry/analyze-capture') && method === 'POST') {
    if (pending.length) fail('The pending approval queue blocks capture analysis (409). Run capture first, then stage a Library scenario.', 409);
    if (!live) {
      const body = options.body as File;
      if (!body || body.size > 16 * 1024 * 1024) fail('Choose a synthetic JSON example under 16 MiB.', 422);
      let capture;
      try { capture = JSON.parse(await body.text()); } catch { fail('The synthetic example must contain valid JSON.', 422); }
      if (capture.schema !== 'chaosgen-synthetic-ui-capture/1') fail('Synthetic demo accepts its labelled UI examples only. No real capture was analyzed.', 422);
      await new Promise(resolve => setTimeout(resolve, 350));
      if (capture.outcome === 'error') fail('Synthetic analysis service unavailable', 503);
      if (capture.outcome === 'refusal' && url.searchParams.get('analysis_mode') !== 'selected') {
        fail('UNSUPPORTED_PROFILE: NO_REGISTERED_BUNDLES (synthetic demo refusal)', 422);
      }
    }
    const selected = url.searchParams.get('analysis_mode') === 'selected';
    const [reference, candidate] = syntheticRegistry.bundles;
    const bundle = live && candidate.recall > reference.recall ? candidate : reference;
    const decision = { bundle_id: bundle.id, reason: 'KEEP_CURRENT', profile: bundle.profile };
    value = { analyzed: true, analysis_mode: live ? undefined : selected ? 'selected' : 'adaptive', synthetic_demo: true,
      metric_series: 4, log_streams: 0, anomalies_found: 0, generated_experiments_count: 0, replaced_unapproved_count: 0,
      candidate_details: live ? undefined : { selection: decision },
      live_model_decision: live ? { mode: 'Synthetic adaptive selection', model: bundle.id,
        reason: `Selected because fixture recall was ${bundle.recall * 100}% versus ${reference.recall * 100}% at equal fixture false-alarm rates.`,
        catalog: 'Two synthetic bundles. No real model, telemetry or validation evidence was used.' } : undefined,
      review: { summary: {
        source_label: 'Synthetic UI demonstration: no real model was run', lookback_hours: 1,
        metric_series: 4, total_samples: 240, feature_rows: 60, log_streams: 0, anomalies_found: 0,
        window_start: null, window_end: null, clustering_label: 'Synthetic example', gatekeeper_line: 'Not used',
        model_effective: bundle.id, telemetry_quality: { policy_id: 'unassessed', coverage_ratio: bundle.coverage } },
        anomalies: [], clusters: [], timeline: [], gatekeeper: [], descriptions: [], compile_results: [], scenarios: [] } };
  } else if (route === '/v1/pending' && method === 'GET') {
    value = { state: pending.length ? 'pending_approval' : 'idle', count: pending.length, pending };
  } else if (route.startsWith('/v1/catalog/') && route.endsWith('/queue') && method === 'POST') {
    if (pending.length) fail('A synthetic scenario is already staged. Reload the demo to clear it.', 409);
    pending = [{ index: 0, scenario_id: 'd'.repeat(64), name: 'Synthetic blocked scenario', target: 'synthetic-service',
      namespace: 'synthetic', fault_types: ['network_latency'], origin: 'catalog', consumed: false,
      readiness_state: 'requires_setup', readiness_reasons: ['Synthetic demo: execution is disabled; no target is connected.'], arm_allowed: false }];
    value = { queued: true, name: pending[0].name, replaced_unapproved_count: 0 };
  } else if (method === 'GET' && route === '/v1/catalog') {
    value = { scenarios: [{ name: 'Synthetic blocked scenario', description: 'Synthetic staging demonstration; never runs a fault.',
      architecture: 'synthetic', fault_type: 'network_latency', tags: ['synthetic'], source: 'synthetic-ui' }] };
  } else if (route === '/v1/status') value = { state: pending.length ? 'pending_approval' : 'idle', pending_count: pending.length };
  else if (route === '/health') value = { status: 'synthetic UI only' };
  else if (route === '/v1/settings' && method === 'GET') value = { settings: { llm_provider: 'synthetic (not connected)', connect: {} } };
  else if (route === '/v1/experiments/history') value = { runs: [], count: 0 };
  else if (route === '/v1/runs/active/log') value = { state: 'idle', active: false, sources: [], lines: [] };
  else if (route === '/v1/telemetry/ready') value = { ready: false, prometheus_configured: false, loki_configured: false };
  else if (route === '/v1/telemetry/check') value = { prometheus: { connected: false, message: 'Synthetic demo: no backend' }, loki: { connected: false, message: 'Synthetic demo: no backend' } };
  else if (route === '/v1/ml-models') value = { models: [] };
  else if (route === '/v1/lab/mesh') value = { state: 'absent', can_prepare: false, can_teardown: false, binding: { available: false } };
  else if (route === '/v1/audit/recent') value = { events: [], count: 0 };
  else if (route === '/v1/verdict/last') fail('No synthetic run or verdict exists.', 404);
  else fail('Synthetic demo: this operation is disabled. No backend request or fault was executed.', 403);
  return value as T;
}
