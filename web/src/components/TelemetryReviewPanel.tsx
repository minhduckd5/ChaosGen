import React, { useMemo, useState } from 'react';
import type { AnalyzeReview, ScenarioReviewRow } from '../lib/analyzeReview';
import { AnomalyTimelineGraph } from './AnomalyTimelineGraph';

type TabId = 'evidence' | 'triage' | 'scenarios';

type Props = {
  review: AnalyzeReview;
  onApproveScenario?: (scenario: ScenarioReviewRow) => void;
  onRejectAll?: () => void;
};

export const TelemetryReviewPanel: React.FC<Props> = ({
  review,
  onApproveScenario,
  onRejectAll,
}) => {
  const [tab, setTab] = useState<TabId>('evidence');
  const [selectedCluster, setSelectedCluster] = useState<number | null>(null);
  const [detail, setDetail] = useState<string>('');
  const [descFilter, setDescFilter] = useState<'all' | 'described' | 'unknown' | 'known'>('all');

  const s = review.summary;
  const frozen = review.frozen_analysis;
  const detectorNames: Record<string, string> = { pooled_median_iqr: 'Pooled median/IQR',
    per_service_median_iqr: 'Per-service median/IQR', isolation_forest: 'Isolation Forest' };
  const detectorName = (name: string) => detectorNames[name] || name;

  const filteredDescriptions = useMemo(() => {
    if (descFilter === 'all') return review.descriptions;
    return review.descriptions.filter((d) => {
      const state = (d.knowledge_state || '').toLowerCase();
      if (descFilter === 'described') return state === 'described' && !d.fallback;
      if (descFilter === 'unknown') return state === 'unknown';
      if (descFilter === 'known') return state === 'known';
      return true;
    });
  }, [review.descriptions, descFilter]);

  function showAnomalyDetail(clusterId: number) {
    setSelectedCluster(clusterId);
    const a = review.anomalies.find((x) => x.source_cluster_id === clusterId);
    const g = review.gatekeeper.find((x) => Number(x.cluster) === clusterId);
    const lines: string[] = [];
    if (a) {
      lines.push(
        // MODIFIED: _system is a reserved unattributed entity, not a Service.
        `Anomaly — ${a.service_name === '_system' ? 'System-wide / unattributed' : a.service_name}`,
        `Severity: ${a.severity.toFixed(2)}`,
        `Window: ${a.time_window}`,
        `Cluster: ${a.source_cluster_id}`,
        `Top signals: ${a.top_features.map((f) => `${f.name} (z=${f.z.toFixed(2)})`).join(', ') || '—'}`,
      );
      if (a.error_pattern) lines.push(`Error pattern: ${a.error_pattern}`);
      if (a.top_features.some((feature) => feature.name.startsWith('other__'))) {
        lines.push('Signal mapping: other__* pools discovered metrics without a declared signal name.');
      }
    }
    if (g) {
      lines.push(
        '',
        `Gatekeeper — ${g.verdict}`,
        `Freq/h: ${g.frequency}  Severity: ${g.severity}`,
        `Entity: ${g.service === '_system' ? 'System-wide / unattributed' : g.service}  Log evidence: ${g.log}`,
        `Describe: ${g.describe}  Downstream: ${g.downstream}`,
        '',
        'Rationale:',
        g.rationale || '—',
      );
      // MODIFIED: show the exact target evidence gap alongside REAL/CHRONIC.
      if (g.actionability_reason) lines.push('', `Actionability: ${g.actionability_reason}`);
    }
    setDetail(lines.join('\n') || 'No detail for this cluster.');
  }

  function exportJson() {
    const exported = frozen ? { ...review, frozen_analysis: { ...frozen, clustering: {
      ...frozen.clustering, label: frozen.clustering.label || 'Groups (k=2, exploratory)',
    } } } : review;
    const blob = new Blob([JSON.stringify(exported, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `chaosgen-advisor-review-${Date.now()}.json`;
    a.click();
    URL.revokeObjectURL(url);
  }

  const tabs: Array<{ id: TabId; label: string }> = [
    { id: 'evidence', label: 'Evidence' },
    { id: 'triage', label: 'Triage' },
    { id: 'scenarios', label: 'Scenarios' },
  ];

  return (
    <div
      className="bg-industrial-900 border border-industrial-800 rounded-lg p-4 font-mono text-xs space-y-3"
      data-testid="telemetry-review-panel"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="font-semibold uppercase tracking-wider text-zinc-200">
            Analysis results
          </div>
          <div className="review-metadata" data-testid="review-summary-line">
            {s.window_start && s.window_end
              ? <span>Window: {s.window_start} to {s.window_end} ({s.lookback_hours.toFixed(1)}h)</span>
              : ''}
            <span className="metadata-source">Source: {s.source_label}</span>
            <span>Series: {s.metric_series}</span><span>Samples: {s.total_samples}</span>
            <span>Feature windows: {s.feature_rows}</span><span>Anomaly groups: {s.anomalies_found}</span>
          </div>
          <p className="text-[11px] text-zinc-400">
            {s.clustering_label ? `Analysis method: ${s.clustering_label}. ` : ''}
            {!frozen && `Gatekeeper: ${s.gatekeeper_line || 'Not reported'}`}
          </p>
          {!frozen && !review.model_decision && !review.live_model_decision && <p className="text-[11px] text-zinc-500 mt-1" data-testid="review-model-line">
            Model: {s.model_effective || 'unknown'}
            {s.model_requested ? ` · requested ${s.model_requested}` : ''}
            {s.ingest_mode ? ` · ingest ${s.ingest_mode}` : ''}
          </p>}
          {review.analysis_mode && !frozen && <p>Mode used: {review.analysis_mode === 'frozen' ? 'Frozen detector pilot' : review.analysis_mode === 'selected' ? 'Selected model' : 'Adaptive capture'}</p>}
          {frozen && <section className="mt-3 space-y-3" aria-label="Frozen pilot review">
            <h3 className="font-semibold">Model decision</h3>
            <p>Frozen detector pilot. {detectorName(frozen.primary_detector)} supplies the primary flags.</p>
            <p>Bundle {frozen.bundle}. Owner pilot reference on workload grounds. Switching {frozen.switching_status.toLowerCase().replace(/_/g, ' ')}.</p>
            <p>Coverage {(frozen.coverage_ratio * 100).toFixed(1)}% ({frozen.scoreable_rows} scoreable, {frozen.unknown_rows} UNKNOWN rows).</p>
            <p>{frozen.limits}</p>
            <p>{frozen.selection_status}</p>
            <details><summary>Artifact pins</summary><p className="break-all">Approval {frozen.approval_sha256}</p><p className="break-all">Manifest {frozen.manifest_sha256}</p></details>
            <h4 className="font-semibold">Detector agreement</h4>
            <p>Pairwise overlaps use the same {frozen.scoreable_rows} scoreable service-minute rows. UNKNOWN rows are excluded.</p>
            <div className="overflow-x-auto"><table className="w-full text-left text-sm">
              <caption className="text-left">Raw flags and pairwise overlap counts</caption>
              <thead><tr><th scope="col">Detector</th><th scope="col">Flagged</th>{frozen.agreement.map(row => <th scope="col" key={row.detector}>{detectorName(row.detector)}</th>)}</tr></thead>
              <tbody>{frozen.agreement.map(row => <tr key={row.detector}>
                <th scope="row">{detectorName(row.detector)}{row.detector === frozen.primary_detector ? ' (primary)' : ''}</th>
                <td>{row.flagged}</td>{frozen.agreement.map(other => <td key={other.detector}>{row.overlap[other.detector]}</td>)}
              </tr>)}</tbody>
            </table></div>
            <p>{frozen.flagged_row_definition}</p>
            <h4 className="font-semibold">{frozen.clustering.label || 'Groups (k=2, exploratory)'}</h4>
            <p role="status">{frozen.clustering.status === 'skipped' ? 'Clustering skipped. ' : ''}{frozen.clustering.reason}</p>
            {frozen.clustering.groups.map(group => <p key={group.cluster_id}>Group {group.cluster_id + 1} contains {group.rows} flagged rows from {group.services.join(', ')}.</p>)}
          </section>}
          {review.model_decision && (
            <div className="mt-2 rounded border border-industrial-700 p-3 text-zinc-300" data-testid="review-model-decision">
              <p>Model: {review.model_decision.bundle_id}</p>
              <p>Selection reason: {review.synthetic_demo ? `${review.model_decision.reason} (synthetic example; no real model decision)` : review.model_decision.reason === 'KEEP_CURRENT' ? 'KEEP_CURRENT — retained the registered reference' : review.model_decision.reason}</p>
              <p>Coverage: {review.model_decision.coverage_ratio === null ? 'Not reported' : `${(review.model_decision.coverage_ratio * 100).toFixed(1)}%`}</p>
              <p>UNKNOWN entities: {review.model_decision.unknown_entities.join(', ') || 'None reported'}</p>
            </div>
          )}
          {review.live_model_decision && (
            <section className="mt-2 rounded border border-industrial-700 p-3 text-zinc-300" data-testid="live-model-decision">
              <h3 className="font-semibold">Model decision</h3>
              <p>Mode: {review.live_model_decision.mode}</p>
              <p>Model: {review.live_model_decision.model || 'None reported'}</p>
              <p>{review.live_model_decision.reason}</p>
              <p>{review.live_model_decision.catalog}</p>
            </section>
          )}
          {s.model_fallback_reason && !review.live_model_decision ? (
            <p className="text-[11px] text-amber-300 mt-1" data-testid="review-model-fallback">
              Model fallback: {s.model_fallback_reason}
            </p>
          ) : null}
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            data-testid="review-export-btn"
            onClick={exportJson}
            className="rounded border border-industrial-700 px-2 py-1 text-zinc-300"
          >
            Export report…
          </button>
          {onRejectAll ? (
            <button
              type="button"
              onClick={onRejectAll}
              className="rounded border border-rose-800 px-2 py-1 text-rose-300"
            >
              Reject all scenarios
            </button>
          ) : null}
        </div>
      </div>

      {s.empty_help ? (
        <pre
          className="whitespace-pre-wrap rounded border border-amber-800 bg-amber-950/40 p-3 text-amber-200 text-[11px]"
          data-testid="review-empty-help"
        >
          {s.empty_help}
        </pre>
      ) : null}

      {/* MODIFIED: Make the exact G1 quality gate visible to the end user. */}
      {s.telemetry_quality && s.telemetry_quality.policy_id !== 'unassessed' ? (
        <div
          data-testid="telemetry-quality"
          className={`rounded border p-2 text-[11px] ${
            s.telemetry_quality.passed
              ? 'border-emerald-900 bg-emerald-950/30 text-emerald-300'
              : 'border-amber-800 bg-amber-950/40 text-amber-200'
          }`}
        >
          Telemetry quality: {s.telemetry_quality.passed ? 'PASS' : 'BLOCKED'} · coverage{' '}
          {(s.telemetry_quality.coverage_ratio * 100).toFixed(1)}% · failed{' '}
          {s.telemetry_quality.failed_queries}/{s.telemetry_quality.query_count} · partial{' '}
          {s.telemetry_quality.partial_queries} · truncated {s.telemetry_quality.truncated_queries} ·{' '}
          {s.telemetry_quality.reason}
          {/* MODIFIED: Explain causal blockers without implying resilient/fail. */}
          {s.telemetry_quality.causal_passed !== undefined ? (
            <div className="mt-1">
              Causal evidence: {s.telemetry_quality.causal_passed ? 'VERIFIED' : 'NOT VERIFIED'}
              {s.telemetry_quality.causal_reasons?.length ? (
                <details>
                  <summary>Evidence requirements ({s.telemetry_quality.causal_reasons.length})</summary>
                  <ul>{s.telemetry_quality.causal_reasons.map((reason, index) => <li key={index}>{reason}</li>)}</ul>
                </details>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}

      {!frozen && <><div className="flex gap-1 border-b border-industrial-800">
        {tabs.map((t) => (
          <button
            key={t.id}
            type="button"
            data-testid={`review-tab-${t.id}`}
            onClick={() => setTab(t.id)}
            className={`px-3 py-1.5 uppercase tracking-wider text-[10px] ${
              tab === t.id
                ? 'border-b-2 border-cyan-500 text-cyan-300'
                : 'text-zinc-500 hover:text-zinc-300'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {tab === 'evidence' ? (
        <div className="space-y-3" data-testid="review-evidence">
          <AnomalyTimelineGraph points={review.timeline} highlightCluster={selectedCluster} />
          <div className="overflow-x-auto rounded border border-industrial-800">
            <table className="w-full text-left">
              <thead className="bg-industrial-950 text-[10px] uppercase text-zinc-500">
                <tr>
                  <th className="px-2 py-1.5">Entity</th>
                  <th className="px-2 py-1.5">Severity</th>
                  <th className="px-2 py-1.5">Top signals</th>
                  <th className="px-2 py-1.5">Window</th>
                </tr>
              </thead>
              <tbody>
                {review.anomalies.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="px-2 py-3 text-zinc-500">
                      No anomaly summaries.
                    </td>
                  </tr>
                ) : (
                  review.anomalies.map((a) => (
                    <tr
                      key={a.source_cluster_id}
                      data-testid={`review-anomaly-${a.source_cluster_id}`}
                      className={`border-t border-industrial-800 cursor-pointer hover:bg-industrial-950 ${
                        selectedCluster === a.source_cluster_id ? 'bg-industrial-950' : ''
                      }`}
                      onClick={() => showAnomalyDetail(a.source_cluster_id)}
                    >
                      <td className="px-2 py-1.5 text-zinc-200">
                        {a.service_name === '_system' ? 'System-wide / unattributed' : a.service_name}
                      </td>
                      <td className="px-2 py-1.5 text-zinc-300">{a.severity.toFixed(2)}</td>
                      <td className="px-2 py-1.5 text-zinc-400 truncate max-w-md">
                        {a.top_features.map((f) => `${f.name} (${f.z.toFixed(2)})`).join(', ') || '—'}
                      </td>
                      <td className="px-2 py-1.5 text-zinc-500 whitespace-nowrap">{a.time_window}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {tab === 'triage' ? (
        <div className="space-y-3" data-testid="review-triage">
          <div className="overflow-x-auto rounded border border-industrial-800">
            <table className="w-full text-left">
              <thead className="bg-industrial-950 text-[10px] uppercase text-zinc-500">
                <tr>
                  <th className="px-2 py-1.5">Cluster</th>
                  <th className="px-2 py-1.5">Verdict</th>
                  <th className="px-2 py-1.5">Freq/h</th>
                  <th className="px-2 py-1.5">Severity</th>
                  <th className="px-2 py-1.5">Log evidence</th>
                  <th className="px-2 py-1.5">Entity</th>
                  <th className="px-2 py-1.5">Describe</th>
                  <th className="px-2 py-1.5">Downstream</th>
                </tr>
              </thead>
              <tbody>
                {review.gatekeeper.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="px-2 py-3 text-zinc-500">
                      No gatekeeper candidates.
                    </td>
                  </tr>
                ) : (
                  review.gatekeeper.map((g) => (
                    <tr
                      key={g.cluster}
                      className="border-t border-industrial-800 cursor-pointer hover:bg-industrial-950"
                      onClick={() => showAnomalyDetail(Number(g.cluster))}
                    >
                      <td className="px-2 py-1.5 text-zinc-200">{g.cluster}</td>
                      <td className="px-2 py-1.5 text-zinc-300">{g.verdict}</td>
                      <td className="px-2 py-1.5 text-zinc-400">{g.frequency}</td>
                      <td className="px-2 py-1.5 text-zinc-400">{g.severity}</td>
                      <td className="px-2 py-1.5 text-zinc-400">{g.log}</td>
                      <td className="px-2 py-1.5 text-zinc-300">
                        {g.service === '_system' ? 'System-wide / unattributed' : g.service}
                      </td>
                      <td className="px-2 py-1.5 text-zinc-400">{g.describe}</td>
                      <td className="px-2 py-1.5 text-zinc-500">{g.downstream}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          {/* MODIFIED: G4 compiler failures remain visible without entering Pending. */}
          {(review.compile_results || []).length > 0 ? (
            <div className="overflow-x-auto rounded border border-industrial-800" data-testid="compile-results">
              <table className="w-full text-left">
                <thead className="bg-industrial-950 text-[10px] uppercase text-zinc-500">
                  <tr>
                    <th className="px-2 py-1.5">Candidate</th>
                    <th className="px-2 py-1.5">Compile status</th>
                    <th className="px-2 py-1.5">Target</th>
                    <th className="px-2 py-1.5">Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {(review.compile_results || []).map((result) => (
                    <tr key={`${result.candidate_id}-${result.status}`} className="border-t border-industrial-800">
                      <td className="px-2 py-1.5 text-zinc-200">{result.candidate_id}</td>
                      <td className="px-2 py-1.5 text-amber-300">{result.status}</td>
                      <td className="px-2 py-1.5 text-zinc-300">
                        {result.target_name || '—'}{result.target_namespace ? ` · ${result.target_namespace}` : ''}
                      </td>
                      <td className="px-2 py-1.5 text-zinc-400">{result.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}

          <div className="flex items-center gap-2">
            <span className="text-zinc-500">Filter:</span>
            <select
              value={descFilter}
              onChange={(e) => setDescFilter(e.target.value as typeof descFilter)}
              className="rounded border border-industrial-700 bg-industrial-950 px-2 py-1 text-zinc-200"
            >
              <option value="all">All</option>
              <option value="described">Described</option>
              <option value="unknown">Unknown</option>
              <option value="known">Known</option>
            </select>
            <span className="text-zinc-600 text-[10px]">
              Promote to catalog remains CLI / Catalog path (web promote API not wired).
            </span>
          </div>

          <div className="overflow-x-auto rounded border border-industrial-800">
            <table className="w-full text-left">
              <thead className="bg-industrial-950 text-[10px] uppercase text-zinc-500">
                <tr>
                  <th className="px-2 py-1.5">Incident</th>
                  <th className="px-2 py-1.5">State</th>
                  <th className="px-2 py-1.5">Title</th>
                  <th className="px-2 py-1.5">Confidence</th>
                  <th className="px-2 py-1.5">Fallback</th>
                </tr>
              </thead>
              <tbody>
                {filteredDescriptions.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="px-2 py-3 text-zinc-500">
                      No descriptions.
                    </td>
                  </tr>
                ) : (
                  filteredDescriptions.map((d) => (
                    <tr
                      key={`${d.source_incident_id}-${d.title}`}
                      className="border-t border-industrial-800 cursor-pointer hover:bg-industrial-950"
                      onClick={() => {
                        setSelectedCluster(d.source_incident_id);
                        setDetail(
                          [
                            d.title,
                            `State: ${d.knowledge_state}${d.fallback ? ' (fallback → conservative HITL scenario)' : ''}`,
                            `Confidence: ${d.confidence.toFixed(2)}`,
                            `Fault: ${d.suggested_fault_type}`,
                            d.failure_reason ? `Describe failure: ${d.failure_reason}` : '',
                            '',
                            'Root cause:',
                            d.root_cause_hypothesis,
                            '',
                            'Repro steps:',
                            ...d.repro_steps.map((s) => `  - ${s}`),
                            '',
                            `Blast radius: ${d.blast_radius_estimate}`,
                          ].join('\n')
                        );
                      }}
                    >
                      <td className="px-2 py-1.5 text-zinc-200">{d.source_incident_id}</td>
                      <td className="px-2 py-1.5 text-zinc-400">{d.knowledge_state}</td>
                      <td className="px-2 py-1.5 text-zinc-300">{d.title}</td>
                      <td className="px-2 py-1.5 text-zinc-400">{d.confidence.toFixed(2)}</td>
                      <td className="px-2 py-1.5 text-zinc-500">{d.fallback ? 'yes' : 'no'}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {tab === 'scenarios' ? (
        <div className="overflow-x-auto rounded border border-industrial-800" data-testid="review-scenarios">
          <table className="w-full text-left">
            <thead className="bg-industrial-950 text-[10px] uppercase text-zinc-500">
              <tr>
                <th className="px-2 py-1.5">Scenario</th>
                <th className="px-2 py-1.5">SCI</th>
                <th className="px-2 py-1.5">Confidence</th>
                <th className="px-2 py-1.5">Action</th>
              </tr>
            </thead>
            <tbody>
              {review.scenarios.length === 0 ? (
                <tr>
                  <td colSpan={4} className="px-2 py-3 text-zinc-500">
                    No scenarios generated — see Triage (Gatekeeper / Descriptions). HITL queue below may still be
                    empty.
                  </td>
                </tr>
              ) : (
                review.scenarios.map((sc) => (
                  <tr
                    key={sc.index}
                    className="border-t border-industrial-800 hover:bg-industrial-950"
                    onClick={() => {
                      if (sc.cluster_id != null) setSelectedCluster(sc.cluster_id);
                      setDetail(
                        [
                          sc.name,
                          `Target: ${sc.target || '—'}  ns=${sc.namespace || '—'}`,
                          `Faults: ${(sc.fault_types || []).join(', ') || '—'}`,
                          `SCI: ${sc.sci != null ? sc.sci.toFixed(3) : '—'}  Confidence: ${
                            sc.confidence != null ? sc.confidence.toFixed(2) : '—'
                          }`,
                          '',
                          'Hypothesis:',
                          sc.hypothesis || '—',
                        ].join('\n')
                      );
                    }}
                  >
                    <td className="px-2 py-1.5 text-zinc-200">{sc.name}</td>
                    <td className="px-2 py-1.5 text-zinc-400">
                      {sc.sci != null ? sc.sci.toFixed(3) : '—'}
                    </td>
                    <td className="px-2 py-1.5 text-zinc-400">
                      {sc.confidence != null ? sc.confidence.toFixed(2) : '—'}
                    </td>
                    <td className="px-2 py-1.5">
                      {onApproveScenario ? (
                        <button
                          type="button"
                          className="rounded border border-emerald-800 px-2 py-0.5 text-emerald-300"
                          onClick={(e) => {
                            e.stopPropagation();
                            onApproveScenario(sc);
                          }}
                        >
                          Approve
                        </button>
                      ) : (
                        <span className="text-zinc-600">use HITL queue</span>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      ) : null}

      <pre
        className="min-h-[6rem] whitespace-pre-wrap rounded border border-industrial-800 bg-industrial-950 p-3 text-[11px] text-zinc-300"
        data-testid="review-detail"
      >
        {detail || 'Select a row to inspect its details.'}
      </pre>
      </>}
    </div>
  );
};
