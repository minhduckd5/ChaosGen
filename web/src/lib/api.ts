import {
  ToolsDetect,
  BatchArmResult, BatchVerdict,
  CatalogBatch,
  BatchCheckReport,
  AuditSummary,
  AuditEvent,
  ExperimentRun,
  PendingResponse,
  StatusResponse,
  TelemetryCheckResponse,
} from '../types';
import type { GuidedCatalogResponse } from './guidedSignals';
import type { VerdictReport } from './verdict';
import { SYNTHETIC_DEMO, syntheticDemoRequest } from '../demo/syntheticDemo';

const OPERATOR_STORAGE_KEY = 'chaosgen_operator_name';
const GATEWAY_SECRET_STORAGE_KEY = 'chaosgen_gateway_secret';

export function getStoredOperator(): string {
  return localStorage.getItem(OPERATOR_STORAGE_KEY) || 'operator';
}

export function setStoredOperator(name: string): void {
  const clean = name.trim() || 'operator';
  localStorage.setItem(OPERATOR_STORAGE_KEY, clean);
}

/** Session-scoped gateway secret (cleared when browser tab closes). */
export function getStoredGatewaySecret(): string {
  return sessionStorage.getItem(GATEWAY_SECRET_STORAGE_KEY) || '';
}

export function setStoredGatewaySecret(secret: string): void {
  const clean = secret.trim();
  if (!clean) {
    sessionStorage.removeItem(GATEWAY_SECRET_STORAGE_KEY);
    return;
  }
  sessionStorage.setItem(GATEWAY_SECRET_STORAGE_KEY, clean);
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  if (SYNTHETIC_DEMO) return syntheticDemoRequest<T>(path, options);
  const headers = new Headers(options.headers || {});
  const method = (options.method || 'GET').toUpperCase();

  // Attach operator + optional gateway secret for mutating operations
  if (['POST', 'PUT', 'DELETE', 'PATCH'].includes(method)) {
    if (!headers.has('X-Operator-Name')) {
      headers.set('X-Operator-Name', getStoredOperator());
    }
    // MODIFIED: Stage 2a — attach X-Gateway-Secret when session has one
    if (!headers.has('X-Gateway-Secret')) {
      const secret = getStoredGatewaySecret();
      if (secret) {
        headers.set('X-Gateway-Secret', secret);
      }
    }
  }

  if (!headers.has('Content-Type') && options.body && typeof options.body === 'string') {
    headers.set('Content-Type', 'application/json');
  }

  const res = await fetch(path, {
    ...options,
    headers,
  });

  if (!res.ok) {
    let errorDetail = `HTTP ${res.status} ${res.statusText}`;
    try {
      const errJson = await res.json();
      const detail = errJson?.detail;
      if (typeof detail === 'string' && detail) errorDetail = detail;
      // e.g. a re-check that failed: {message, checks}; name the failed checks instead of "[object Object]"
      else if (detail && typeof detail === 'object') errorDetail = typeof detail.message === 'string'
        ? [detail.message, ...(Array.isArray(detail.checks) ? detail.checks : [])
          .filter((c: { status?: string }) => c.status === 'fail')
          .map((c: { where?: string; check?: string; detail?: string }) => `${c.where ? `${c.where} · ` : ''}${c.check}: ${c.detail}`)].join(' ')
        : JSON.stringify(detail);
    } catch {
      // keep default message
    }
    const err = new Error(errorDetail) as Error & { status?: number };
    err.status = res.status;
    throw err;
  }

  return res.json() as Promise<T>;
}

const labMeshQuery = (system?: string) => (system ? `?system=${encodeURIComponent(system)}` : '');

export const api = {
  generateFrozenReviewScenarios: (id: string) => request<{ queued: number; review: import('./analyzeReview').AnalyzeReview }>(
    `/v1/telemetry/frozen-review/${encodeURIComponent(id)}/generate`, { method: 'POST' }),
  getFrozenPilotStatus: () => request<{ enabled: boolean; live_enabled: boolean }>('/v1/telemetry/frozen-status'),
  analyzeFrozenWindow: (start: number, end: number, clustering_mode: 'fixed' | 'auto' = 'fixed', n_clusters = 2) => request<import('./analyzeTelemetryJob').AnalyzeTelemetryResult>('/v1/telemetry/analyze-frozen-window', {
    method: 'POST', body: JSON.stringify({ start, end, clustering_mode, n_clusters }),
  }),
  // Live analysis with the current evidence pipeline: read-only collection from the approved lab Prometheus.
  analyzeLiveEvidence: (observationMinutes: number, inspectModel: boolean,
    options?: { baselineHours?: number; observationStart?: number; baselineEnd?: number; system?: string; autoGenerate?: boolean }) =>
    request<import('./analyzeEvidence').EvidenceResult & { live_window: import('./analyzeEvidence').LiveWindow }>(
      `/v1/telemetry/analyze-live-evidence?observation_minutes=${observationMinutes}&inspect_model=${inspectModel}`
        + (options?.baselineHours ? `&baseline_hours=${options.baselineHours}` : '')
        + (options?.observationStart !== undefined ? `&observation_start=${options.observationStart}` : '')
        + (options?.baselineEnd !== undefined ? `&baseline_end=${options.baselineEnd}` : '')
        + (options?.system ? `&system=${encodeURIComponent(options.system)}` : '')
        + (options?.autoGenerate === false ? '&auto_generate=false' : ''),
      { method: 'POST' }),
  // Repo-pinned evidence system profiles (bare metal); Boutique is the default and has no profile.
  listSystemProfiles: () => request<import('./systemProfiles').SystemProfilesResponse>('/v1/telemetry/systems'),
  // One read-only `up` query per unit and entry point of the saved profile.
  // Write-only: the Prometheus password of a saved Connect profile goes to the server's secrets file.
  putSystemPassword: (id: string, password: string) => request<{ saved: boolean }>(
    `/v1/telemetry/systems/${encodeURIComponent(id)}/password`, { method: 'PUT', body: JSON.stringify({ password }) }),
  testSystemProfile: (id: string) => request<import('./systemProfiles').SystemTestResult>(
    `/v1/telemetry/systems/${encodeURIComponent(id)}/test`, { method: 'POST' }),
  // Bare Metal faults: dry-run plan, Send to queue (approval), Arm (runs), Halt (reverts now).
  planHostFault: (id: string, body: import('./hostFaults').HostFaultRequest) => request<import('./hostFaults').HostFaultPlanResult>(
    `/v1/telemetry/systems/${encodeURIComponent(id)}/fault-plan`, { method: 'POST', body: JSON.stringify(body) }),
  queueHostFault: (id: string, body: import('./hostFaults').HostFaultRequest) => request<import('./hostFaults').HostFaultRow>(
    `/v1/telemetry/systems/${encodeURIComponent(id)}/fault-queue`, { method: 'POST', body: JSON.stringify(body) }),
  checkHostScenario: (id: string, body: import('./hostFaults').HostScenarioRequest) =>
    request<import('./hostFaults').HostScenarioCheck>(
      `/v1/telemetry/systems/${encodeURIComponent(id)}/scenario-check`, { method: 'POST', body: JSON.stringify(body) }),
  // sourceTemplate: the Catalog entry the builder was filled from; it lists the run in its history
  // sourceProposal: the generated proposal the draft was loaded from; the run keeps answering its incident
  queueHostScenario: (id: string, scenario: import('./hostFaults').HostScenarioRequest, contentId: string, sourceTemplate?: string,
    sourceProposal?: string) =>
    request<import('./hostFaults').HostFaultRow>(`/v1/telemetry/systems/${encodeURIComponent(id)}/scenario-queue`,
      { method: 'POST', body: JSON.stringify({ scenario, content_id: contentId, ...(sourceTemplate ? { source_template: sourceTemplate } : {}),
        ...(sourceProposal ? { source_proposal: sourceProposal } : {}) }) }),
  generateHostScenarios: (id: string, body: import('./hostFaults').GenerateRequest) =>
    request<import('./hostFaults').GenerateResult>(`/v1/telemetry/systems/${encodeURIComponent(id)}/generate-scenarios`,
      { method: 'POST', body: JSON.stringify(body) }),
  // how the latest automatic generation after an Analyze ended (running / generated / none_valid / failed)
  getAutoGeneration: (id: string) => request<import('./hostFaults').AutoGeneration>(
    `/v1/telemetry/systems/${encodeURIComponent(id)}/auto-generation`),
  listHostFaults: () => request<{ items: import('./hostFaults').HostFaultRow[]; running: string[] }>('/v1/host-faults'),
  // Pending approvals: generated proposals. Approve checks again and queues (never runs); a proposal is never armable.
  listHostProposals: () => request<{ items: import('./hostFaults').HostProposal[] }>('/v1/host-proposals'),
  approveHostProposal: (id: string) => request<{ approved: boolean; run_id?: string; queue_id?: string }>(
    `/v1/host-proposals/${encodeURIComponent(id)}/approve`, { method: 'POST' }),
  // reason (optional): the next model generation on this system is told why, so it does not propose it again
  rejectHostProposal: (id: string, reason?: string) => request<{ rejected: boolean }>(
    `/v1/host-proposals/${encodeURIComponent(id)}/reject`, { method: 'POST', ...(reason ? { body: JSON.stringify({ reason }) } : {}) }),
  batchFromProposal: (id: string) => request<{ saved: boolean; name: string }>(
    `/v1/host-proposals/${encodeURIComponent(id)}/batch`, { method: 'POST' }),
  // Catalog: a checked Bare Metal batch, saved beside the Kubernetes batches (listed and deleted with them).
  saveHostTemplate: (id: string, scenario: import('./hostFaults').HostScenarioRequest, contentId: string,
    filing: { description?: string; architecture?: string; tags?: string[]; hypothesis?: string } = {}) =>
    request<{ saved: boolean; name: string }>(`/v1/telemetry/systems/${encodeURIComponent(id)}/template`,
      { method: 'POST', body: JSON.stringify({ scenario, content_id: contentId, ...filing }) }),
  templateFromProposal: (id: string) => request<{ saved: boolean; name: string }>(
    `/v1/host-proposals/${encodeURIComponent(id)}/template`, { method: 'POST' }),
  // Catalog templates: the fault configuration without targets (built-in, saved and promoted).
  listTemplates: () => request<{ count: number; templates: import('../types').CatalogTemplate[] }>('/v1/templates'),
  saveTemplate: (batch: unknown, filing: { description?: string; architecture?: string; tags?: string[]; hypothesis?: string } = {}) =>
    request<{ saved: boolean; name: string }>('/v1/templates', { method: 'POST', body: JSON.stringify({ batch, ...filing }) }),
  deleteTemplate: (name: string) => request<{ deleted: boolean; name: string }>(
    `/v1/templates/${encodeURIComponent(name)}`, { method: 'DELETE' }),
  restoreBuiltinTemplates: () => request<{ restored: string[] }>('/v1/templates/restore-builtins', { method: 'POST' }),
  saveHostBatch: (id: string, scenario: import('./hostFaults').HostScenarioRequest, contentId: string,
    filing: { description?: string; architecture?: string; tags?: string[]; hypothesis?: string; source_template?: string } = {}) =>
    request<{ saved: boolean; name: string }>(`/v1/telemetry/systems/${encodeURIComponent(id)}/batch-template`,
      { method: 'POST', body: JSON.stringify({ scenario, content_id: contentId, ...filing }) }),
  armHostFault: (runId: string) => request<{ run_id: string; state: string }>(
    `/v1/host-faults/${encodeURIComponent(runId)}/arm`, { method: 'POST' }),
  haltHostFault: (runId: string) => request<{ run_id: string; halt: string }>(
    `/v1/host-faults/${encodeURIComponent(runId)}/halt`, { method: 'POST' }),
  deleteHostFault: (runId: string) => request<{ deleted: string }>(
    `/v1/host-faults/${encodeURIComponent(runId)}`, { method: 'DELETE' }),
  // On-demand SSH tunnels of Kubernetes profiles: opened by Test/Analyze or by hand, closed when idle.
  listTunnels: () => request<{ tunnels: import('./systemProfiles').TunnelStatus[] }>('/v1/telemetry/tunnels'),
  openTunnel: (id: string) => request<import('./systemProfiles').TunnelStatus>(
    `/v1/telemetry/systems/${encodeURIComponent(id)}/tunnel/open`, { method: 'POST' }),
  closeTunnel: (id: string) => request<import('./systemProfiles').TunnelStatus>(
    `/v1/telemetry/systems/${encodeURIComponent(id)}/tunnel/close`, { method: 'POST' }),
  analyzeCapture: (file: File, mode: 'adaptive' | 'selected' | 'frozen' = 'adaptive') =>
    request<import('./analyzeTelemetryJob').AnalyzeTelemetryResult>(`/v1/telemetry/analyze-capture${mode !== 'adaptive' ? `?analysis_mode=${mode}` : ''}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Capture-Provenance': 'synthetic-lab-aggregates' },
      body: file,
    }),
  analyzeEvidence: (observations: File[], baseline: File[], inspectModel: boolean,
    http?: { observation?: File; baseline?: File[] }) => {
    const jsonArray = (files: File[]) => files.flatMap((file, i) => i ? [',', file] : [file]);
    const body = new Blob(['{"observations":[', ...jsonArray(observations),
      '],"baseline":[', ...jsonArray(baseline), ']',
      ...(http?.observation ? [',"http":', http.observation] : []),
      ...(http?.baseline?.length ? [',"http_baseline":[', ...jsonArray(http.baseline), ']'] : []),
      '}'], { type: 'application/json' });
    if (body.size > 16 * 1024 * 1024) return Promise.reject(new Error('The combined upload exceeds 16 MiB.'));
    return request<import('./analyzeEvidence').EvidenceResult>(
      `/v1/telemetry/analyze-capture?analysis_mode=evidence&inspect_model=${inspectModel}${inspectModel ? '&inspect_scope=flagged' : ''}`, {
        method: 'POST', body,
        headers: { 'Content-Type': 'application/json', 'X-Capture-Provenance': 'synthetic-lab-aggregates' },
      });
  },
  // Status & Health
  getStatus: () => request<StatusResponse>('/v1/status'),
  getHealth: () => request<{ status: string }>('/health'),

  // Pending HITL Gate
  getPending: () => request<PendingResponse>('/v1/pending'),
  // Gate 1 never injects. Gate 2 runs only what gate 1 (or the Catalog) put in the pending queue.
  approveScript: (index: number, scenarioId: string) => {
    if (!/^[a-f0-9]{64}$/.test(scenarioId || '')) return Promise.reject(new Error('Approval requires the current scenario fingerprint. Refresh the approval queue.'));
    return request<{ approved: boolean; reason?: string }>(`/v1/pending/${index}/approve-script?expected_scenario_id=${encodeURIComponent(scenarioId)}`, {
      method: 'POST',
    });
  },
  armPending: (index: number, scenarioId: string) => {
    if (!/^[a-f0-9]{64}$/.test(scenarioId || '')) return Promise.reject(new Error('Arm requires the current scenario fingerprint. Refresh the pending queue.'));
    return request<{ ran: boolean; outcome?: string; reason?: string }>(`/v1/pending/${index}/arm?expected_scenario_id=${encodeURIComponent(scenarioId)}`, {
      method: 'POST',
    });
  },
  // --- START MODIFICATION ---
  // MS-Q2: active-run verbose (journal / CTK / audit)
  getActiveRunLog: () =>
    request<{
      run_id?: string | null;
      state: string;
      active: boolean;
      infra_id?: string | null;
      experiment_name?: string | null;
      journal_path?: string | null;
      sources: string[];
      lines: string[];
    }>('/v1/runs/active/log'),
  // --- END MODIFICATION ---
  rejectPending: (index: number, scenarioId?: string) =>
    request<{ ok: boolean; remaining: number; state: string }>(`/v1/pending/${index}/reject${scenarioId ? `?expected_scenario_id=${encodeURIComponent(scenarioId)}` : ''}`, {
      method: 'POST',
    }),
  rejectAllPending: (stage: import('../types').QueueStage) =>
    request<{ ok: boolean; state: string }>(`/v1/pending/reject-all?stage=${stage}`, {
      method: 'POST',
    }),

  getTargetInventory: (profile: string) =>
    request<import('../types').TargetInventory>('/v1/connect/kubernetes/inventory', {
      method: 'POST',
      body: JSON.stringify({ profile }),
    }),
  setUpTarget: (body: { profile: string; namespace: string; name: string; role?: string; min_ready: number; within_seconds: number }) =>
    request<{ saved: boolean; role: string; has_check: boolean; has_abort: boolean }>('/v1/settings/target-setup', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Experiments & Control
  getHistory: () =>
    request<{ count: number; runs: ExperimentRun[] }>('/v1/experiments/history'),
  runDirect: (experiment: unknown) =>
    request<{ status: string; run_id?: string; result: unknown }>('/v1/experiments/run', {
      method: 'POST',
      body: JSON.stringify(experiment),
    }),
  halt: (targetScope: string = 'global') => {
    const q = encodeURIComponent(targetScope || 'global');
    return request<{
      ctk_aborted?: boolean;
      state?: string;
      path_used?: string;
      target_scope?: string;
    }>(`/v1/halt?target_scope=${q}`, {
      method: 'POST',
    });
  },
  sweepOrphans: (olderThanSeconds = 3600) =>
    request<{ swept: boolean; removed_count: number; removed: unknown[] }>(
      `/v1/orphan-sweep?older_than_seconds=${olderThanSeconds}`,
      { method: 'POST' }
    ),

  // Batch: read-only check and plan; never injects or queues
  checkBatch: (batch: unknown) =>
    request<BatchCheckReport>('/v1/batch/check', { method: 'POST', body: JSON.stringify(batch) }),
  // Sending is the operator's script approval; it needs the content_id from a passing Check. Never injects.
  queueBatch: (batch: unknown, expectedContentId: string, sourceTemplate?: string, sourceProposal?: string) =>
    request<{ queued: boolean; injected: false; content_id: string; names: string[] }>('/v1/batch/queue', {
      method: 'POST', body: JSON.stringify({ batch, expected_content_id: expectedContentId,
        ...(sourceTemplate ? { source_template: sourceTemplate } : {}),
        ...(sourceProposal ? { source_proposal: sourceProposal } : {}) }),
    }),
  // read-only: the batch one finished run approved, its profile, Catalog entry and proposal, to edit it in the Run builder
  batchRunRequest: (queueId: string) =>
    request<{ queue_id: string; batch: import('./runDraft').BatchBody; infra_id: string | null;
      source_template: string | null; source_proposal: string | null }>(`/v1/batch/runs/${encodeURIComponent(queueId)}/request`),
  // Catalog as a knowledge base. An entry saved before a run is DESCRIBED; only an answered run (PASS or
  // FAIL), confirmed by the operator, makes one KNOWN. Neither call queues or injects.
  // Add to Catalog: the run becomes a new KNOWN template (targets as slots); empty filing comes from its source entry.
  // separate: the operator saw the Catalog's twin of this experiment and keeps the run as its own entry anyway
  addRunToCatalog: (body: { environment: 'kubernetes' | 'host'; run_id: string; name?: string; hypothesis?: string;
    residual_risk?: string; separate?: boolean }) =>
    request<{ saved: boolean; name: string; knowledge: import('../types').CatalogKnowledge }>('/v1/catalog/from-run',
      { method: 'POST', body: JSON.stringify(body) }),
  // Mark KNOWN: the entry the run was filled from (and a batch's source template) becomes KNOWN
  // name: another entry that holds exactly this run's experiment (a twin); omitted, the entry the run was filled from
  markRunKnown: (body: { environment: 'kubernetes' | 'host'; run_id: string; residual_risk?: string; name?: string }) =>
    request<{ marked: string[]; knowledge: import('../types').CatalogKnowledge }>('/v1/catalog/mark-known',
      { method: 'POST', body: JSON.stringify(body) }),
  // Catalog entries that already hold this finished run's experiment (targets may differ), besides its own source entry
  catalogTwins: (environment: 'kubernetes' | 'host', runId: string) =>
    request<{ run_id: string; source: string | null; twins: { name: string; kind: 'template' | 'batch'; state: 'KNOWN' | 'DESCRIBED' }[] }>(
      `/v1/catalog/twins?environment=${environment}&run_id=${encodeURIComponent(runId)}`),
  // every run filled from one Catalog entry, rebuilt from the verdicts on read; listed, never scored
  listEntryRuns: (name: string) => request<{ name: string; known: boolean; count: number; runs: import('../types').CatalogRun[] }>(
    `/v1/catalog/runs?name=${encodeURIComponent(name)}`),

  // read-only: lists CRDs and probes the Chaos Mesh controller on the execution profile
  detectTools: () => request<ToolsDetect>('/v1/tools/detect', { method: 'POST' }),
  listBatchTemplates: () => request<{ count: number; templates: CatalogBatch[] }>('/v1/batch/templates'),
  // Requires the content_id of a passing Check. Never queues or injects.
  saveBatchTemplate: (batch: unknown, expectedContentId: string,
    filing?: { architecture: string; tags: string[]; hypothesis?: string }, sourceTemplate?: string) =>
    request<{ saved: boolean; name: string }>('/v1/batch/templates', {
      method: 'POST', body: JSON.stringify({ batch, expected_content_id: expectedContentId, ...filing,
        ...(sourceTemplate ? { source_template: sourceTemplate } : {}) }),
    }),
  deleteBatchTemplate: (name: string) =>
    request<{ deleted: boolean; name: string }>(`/v1/batch/templates/${encodeURIComponent(name)}`, { method: 'DELETE' }),
  // HIGH risk: injects stage by stage; stops at the first stage that does not PASS or at HALT.
  // Arms one queued copy: every Send to queue is its own copy with its own queue_id.
  armBatch: (queueId: string) =>
    request<BatchArmResult>(`/v1/batch/arm?queue_id=${encodeURIComponent(queueId)}`, { method: 'POST' }),
  // Takes one queued copy out of the queue. Never injects; refused while that copy is running.
  removeBatch: (queueId: string) =>
    request<{ removed: boolean; batch: string; queue_id: string; names: string[] }>(
      `/v1/batch/queue/${encodeURIComponent(queueId)}`, { method: 'DELETE' }),
  // The saved verdict of the last batch armed. 404 when none has run.
  getBatchVerdict: () => request<BatchVerdict>('/v1/batch/verdict'),

  // Audit & Verdict
  getAuditRecent: (limit = 50) =>
    request<{ count: number; events: AuditEvent[] }>(`/v1/audit/recent?limit=${limit}`),
  getAuditSummary: () =>
    request<AuditSummary>('/v1/audit/summary'),
  // MODIFIED: use the persisted operational verdict contract across web views.
  getLastVerdict: () =>
    request<VerdictReport>('/v1/verdict/last'),
  getRunVerdict: (runId: string) =>
    request<VerdictReport>(`/v1/verdict/run/${encodeURIComponent(runId)}`),

  // Telemetry
  getTelemetryReady: () =>
    request<{ prometheus_configured: boolean; loki_configured: boolean; ready: boolean }>(
      '/v1/telemetry/ready'
    ),
  checkTelemetry: (urls?: { prom_url?: string; loki_url?: string }) =>
    request<TelemetryCheckResponse>('/v1/telemetry/check', {
      method: 'POST',
      body: urls ? JSON.stringify(urls) : undefined,
    }),
  // --- START MODIFICATION ---
  // Guided Discovery (legacy GUI golden signals) for Telemetry tab
  guidedDiscover: (body?: { prom_url?: string; loki_url?: string; namespace?: string }) =>
    request<GuidedCatalogResponse>('/v1/telemetry/guided-discover', {
      method: 'POST',
      body: JSON.stringify(body ?? {}),
    }),
  // --- END MODIFICATION ---
  analyzeTelemetry: (payload: {
    lookback_hours: number;
    source?: 'live' | 'export';
    llm_provider?: string;
    ingest_mode?: 'default' | 'custom';
    custom_queries?: Array<Record<string, unknown>>;
    scope_namespace?: string;
    skip_gatekeeper?: boolean;
    generate_scenarios?: boolean;
    model_path?: string;
    live_model_mode?: 'configured' | 'fit';
    clustering_mode?: string;
    n_clusters?: number;
  }) => {
    return request<import('./analyzeTelemetryJob').AnalyzeTelemetryResult>('/v1/telemetry/analyze', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  // MODIFIED: poll during Analyze for OUTPUT progress breadcrumbs
  getTelemetryAnalyzeProgress: () =>
    request<{
      phase: string;
      message: string;
      seq: number;
      updated_at: number;
    }>('/v1/telemetry/analyze/progress'),

  getModules: () =>
    request<{
      count: number;
      modules: Array<{ name: string; actions: string[]; status: Record<string, unknown> }>;
    }>('/v1/modules'),

  getMlModels: () =>
    request<import('./analyzeTelemetryJob').LiveModelCatalog>('/v1/ml-models'),

  // Settings
  getSettings: () =>
    request<{ settings: Record<string, unknown> }>('/v1/settings'),
  updateSettings: (settings: Record<string, unknown>) =>
    request<{ saved: boolean; settings: Record<string, unknown> }>('/v1/settings', {
      method: 'PUT',
      body: JSON.stringify(settings),
    }),

  // --- START MODIFICATION ---
  // MS-LLM-Secrets / Settings UI: allowlisted secrets + AI probe
  getSecrets: () => {
    const headers: Record<string, string> = {
      'X-Operator-Name': getStoredOperator(),
    };
    const secret = getStoredGatewaySecret();
    if (secret) headers['X-Gateway-Secret'] = secret;
    return request<{
      secrets: Array<{ key: string; is_set: boolean; value?: string | null }>;
    }>('/v1/secrets', { headers });
  },
  putSecrets: (body: Record<string, string>) =>
    request<{
      saved: boolean;
      updated_keys: string[];
      secrets: Array<{ key: string; is_set: boolean; value?: string | null }>;
    }>('/v1/secrets', {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  checkAi: () =>
    request<{
      ok: boolean;
      provider: string;
      model?: string | null;
      base_url?: string | null;
      message: string;
    }>('/v1/ai/check', { method: 'POST', body: '{}' }),
  // --- END MODIFICATION ---

  // --- START MODIFICATION ---
  // Stage 2b: suggestion-only chat + human-gated HITL staging
  chat: (body: {
    messages: { role: string; content: string }[];
    target_context?: string;
    provider?: string;
  }) =>
    request<{
      message: { role: string; content: string };
      action_cards: Array<{
        card_id: string;
        title: string;
        fault_type: string;
        target: string;
        duration: string;
        parameters: Record<string, unknown>;
        rationale: string;
        confidence: number;
        raw_ucal_yaml: string;
        namespace?: string | null;
      }>;
      stubbed?: boolean;
    }>('/v1/chat', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  queueChatAction: (
    card: {
      card_id: string;
      title: string;
      fault_type: string;
      target: string;
      duration: string;
      parameters: Record<string, unknown>;
      rationale: string;
      confidence: number;
      raw_ucal_yaml: string;
      namespace?: string | null;
    },
  ) =>
    request<{
      queued: boolean;
      injected: boolean;
      name: string;
      state: string;
    }>('/v1/chat/queue-action', {
      method: 'POST',
      body: JSON.stringify(card),
    }),
  // --- END MODIFICATION ---

  // --- START MODIFICATION ---
  // MS-B: probes of last-saved connect config. Bodies never carry host, url, or path overrides.
  testConnectKubernetes: (body?: { context?: string }) =>
    request<{ ok: boolean; target: string; message: string }>('/v1/connect/kubernetes/test', {
      method: 'POST',
      body: JSON.stringify(body ?? {}),
    }),
  testConnectDocker: () =>
    request<{ ok: boolean; target: string; message: string }>('/v1/connect/docker/test', {
      method: 'POST',
      body: '{}',
    }),
  testConnectBroker: (use: 'bootstrap' | 'admin' = 'bootstrap') =>
    request<{ ok: boolean; target: string; message: string }>('/v1/connect/broker/test', {
      method: 'POST',
      body: JSON.stringify({ use }),
    }),
  testConnectToxiproxy: () =>
    request<{ ok: boolean; target: string; message: string }>('/v1/connect/toxiproxy/test', {
      method: 'POST',
      body: '{}',
    }),
  testConnectHost: (body?: { profile_id?: string }) =>
    request<{ ok: boolean; target: string; message: string }>('/v1/connect/host/test', {
      method: 'POST',
      body: JSON.stringify(body ?? {}),
    }),
  // --- END MODIFICATION ---

  // --- START MODIFICATION ---
  // Lab Mesh PR3: Prepare / End-lab session
  // system: a Kubernetes Connect profile id; omitted, the active profile (the Boutique lab).
  getLabMeshStatus: (system?: string) => request<LabMeshStatus>(`/v1/lab/mesh${labMeshQuery(system)}`),
  prepareLabMesh: (system?: string) =>
    request<LabMeshPrepareResponse>(`/v1/lab/mesh/prepare${labMeshQuery(system)}`, { method: 'POST', body: '{}' }),
  teardownLabMesh: (system?: string) =>
    request<LabMeshTeardownResponse>(`/v1/lab/mesh/teardown${labMeshQuery(system)}`, { method: 'POST', body: '{}' }),
  // --- END MODIFICATION ---
};

export type LabMeshBinding = {
  available: boolean;
  reasons?: string[];
  helm_path?: string | null;
  context?: string | null;
  profile_id?: string | null;
  fingerprint_key?: string | null;
};

export type LabMeshStatus = {
  state: string;
  session_id?: string | null;
  fingerprint_key?: string | null;
  error?: string | null;
  crds_retained?: boolean;
  inventory?: Record<string, unknown>;
  chart?: string;
  chart_version?: string;
  can_prepare?: boolean;
  can_teardown?: boolean;
  claims_blocked?: boolean;
  run_claimed?: boolean;
  active_run?: boolean;
  auto_approve?: boolean;
  auto_inject?: boolean;
  binding?: LabMeshBinding;
};

export type LabMeshPrepareResponse = {
  prepared: boolean;
  auto_approved: boolean;
  auto_injected: boolean;
  session: LabMeshStatus;
  operator?: string;
};

export type LabMeshTeardownResponse = {
  torn_down: boolean;
  foreign_deleted: boolean;
  crds_retained: boolean;
  session: LabMeshStatus;
  operator?: string;
};
