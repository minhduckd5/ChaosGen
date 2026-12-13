import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api } from '../lib/api';
import type { AnalyzeReview, FrozenAnalysis, ScenarioReviewRow } from '../lib/analyzeReview';
import { AnomalyTimelineGraph } from './AnomalyTimelineGraph';

type TabId = 'evidence' | 'triage' | 'scenarios';
type FrozenScore = NonNullable<FrozenAnalysis['scores']>[number];
const inspectionPageSize = 25;

type Props = {
  review: AnalyzeReview;
  onApproveScenario?: (scenario: ScenarioReviewRow) => void;
  onRejectAll?: () => void;
};

export const TelemetryReviewPanel: React.FC<Props> = ({
  review: analyzedReview,
  onApproveScenario,
  onRejectAll,
}) => {
  const [tab, setTab] = useState<TabId>('evidence');
  const [selectedService, setSelectedService] = useState('');
  const [timelineTime, setTimelineTime] = useState<string>();
  const [inspection, setInspection] = useState<{ title: string; rows: FrozenScore[] }>();
  const [inspectionPage, setInspectionPage] = useState(0);
  const inspectionHeadingId = useId();
  const inspectionHeading = useRef<HTMLHeadingElement>(null);
  const inspectionTrigger = useRef<HTMLButtonElement | null>(null);
  const triageTab = useRef<HTMLButtonElement>(null);
  const [selectedCluster, setSelectedCluster] = useState<number | null>(null);
  const [detail, setDetail] = useState<string>('');
  const [descFilter, setDescFilter] = useState<'all' | 'described' | 'unknown' | 'known'>('all');

  const client = useQueryClient();
  const generation = useMutation({
    mutationFn: api.generateFrozenReviewScenarios,
    retry: false,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['pending'] });
      void client.invalidateQueries({ queryKey: ['status'] });
      setTab('triage');
    },
  });
  const advisor = generation.data?.review;
  const review = advisor ? {
    ...analyzedReview,
    summary: { ...analyzedReview.summary, gatekeeper_line: advisor.summary.gatekeeper_line },
    gatekeeper: advisor.gatekeeper,
    descriptions: advisor.descriptions,
    compile_results: advisor.compile_results,
    scenarios: advisor.scenarios,
  } : analyzedReview;
  const reviewId = review.review_id;

  const s = review.summary;
  const frozen = review.frozen_analysis;
  const detectorNames: Record<string, string> = { pooled_median_iqr: 'Pooled median/IQR',
    per_service_median_iqr: 'Per-service median/IQR', isolation_forest: 'Isolation Forest' };
  const detectorName = (name: string) => detectorNames[name] || name;
  const frozenRows = frozen?.scores ?? [];
  const primary = frozen?.primary_detector ?? '';
  const services = [...new Set(frozenRows.map(row => row.service))].sort();
  const service = services.includes(selectedService) ? selectedService
    : frozenRows.find(row => row.detectors[primary]?.flagged)?.service ?? services[0];
  const serviceRows = frozenRows.filter(row => row.service === service).sort((a, b) => a.bin_start - b.bin_start);
  const frozenTimeline = serviceRows.flatMap((row, index) => {
    const reading = row.detectors[primary];
    if (reading?.score == null) return [];
    const previous = serviceRows[index - 1];
    return [{
      t: new Date(row.bin_start * 1000).toISOString(),
      score: reading.score,
      cluster: row.cluster_id ?? -1,
      anomalous: reading.flagged === true,
      breakBefore: previous != null &&
        (previous.detectors[primary]?.score == null || row.bin_start - previous.bin_start !== 60),
    }];
  });

  useEffect(() => {
    if (inspection && tab === 'triage') inspectionHeading.current?.focus();
  }, [inspection, tab]);

  function inspect(title: string, matches: (row: FrozenScore) => boolean, trigger: HTMLButtonElement) {
    const rows = frozenRows.filter(matches).sort((a, b) => a.bin_start - b.bin_start || a.service.localeCompare(b.service));
    inspectionTrigger.current = trigger;
    setInspection({ title, rows });
    setInspectionPage(0);
  }

  function inspectDetectorFlags(count: number, detector: string, other = detector) {
    if (!count || !frozenRows.length) return count;
    const title = detector === other ? `${detectorName(detector)} flags`
      : `${detectorName(detector)} and ${detectorName(other)} overlap`;
    return <button type="button" className="review-inspect-link" aria-label={`Inspect ${title}, ${count} rows`}
      onClick={event => inspect(title, row =>
        row.detectors[detector]?.flagged === true && row.detectors[other]?.flagged === true, event.currentTarget)}>
      {count}
    </button>;
  }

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
    const { review_id: _reviewId, ...exportable } = review;
    const exported = frozen ? { ...exportable, frozen_analysis: { ...frozen, clustering: {
      ...frozen.clustering, label: frozen.clustering.label || 'Groups (k=2, exploratory)',
    } } } : exportable;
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
      className="review-panel ui-panel"
      data-testid="telemetry-review-panel"
    >
      <header className="review-header">
        <h2>Analysis results</h2>
        <div className="review-actions">
          {frozen && reviewId && (
            <button type="button" className="ui-button ui-button-primary"
              onClick={() => generation.mutate(reviewId)}
              disabled={generation.isPending || generation.isSuccess || !frozen.clustering.flagged_rows}>
              {generation.isPending ? 'Generating scenarios…' : 'Generate scenarios'}
            </button>
          )}
          <button
            type="button"
            data-testid="review-export-btn"
            onClick={exportJson}
            className="ui-button"
          >
            Export report
          </button>
          {onRejectAll ? (
            <button
              type="button"
              onClick={onRejectAll}
              className="rounded border border-industrial-700 px-2 py-1 text-zinc-400 hover:text-collapsed hover:border-collapsed-border"
            >
              Reject all scenarios
            </button>
          ) : null}
        </div>
      </header>
      {frozen && reviewId && (
        <p className="review-note">Generation sends numeric evidence to the configured Advisor provider and stages blocked drafts.</p>
      )}
      {generation.isError && <p role="alert" className="text-collapsed">{generation.error.message}</p>}
      {generation.data && <p role="status" className="review-note">
        {generation.data.queued > 0 ? <>
          {generation.data.queued} draft(s) staged. Review them in <Link className="underline" to="/telemetry#approvals">Pending approvals</Link>.
        </> : 'No scenario draft passed the Advisor checks. See Triage for details.'}
      </p>}
      <div>
          <div className="review-metadata" data-testid="review-summary-line">
            <span><strong>Source</strong> {s.source_label}</span>
            {s.window_start && s.window_end && (
              <span><strong>Window</strong> {s.window_start} to {s.window_end} ({s.lookback_hours.toFixed(1)}h)</span>
            )}
          </div>
          <dl className="review-metrics">
            <div><dt>Series</dt><dd>{s.metric_series}</dd></div>
            <div><dt>Samples</dt><dd>{s.total_samples}</dd></div>
            <div><dt>Feature windows</dt><dd>{s.feature_rows}</dd></div>
            <div><dt>Anomaly groups</dt><dd>{s.anomalies_found}</dd></div>
          </dl>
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
            <p className="text-[11px] text-recovered mt-1" data-testid="review-model-fallback">
              Model fallback: {s.model_fallback_reason}
            </p>
          ) : null}
      </div>

      {s.empty_help ? (
        <pre
          className="whitespace-pre-wrap rounded border border-recovered-border bg-recovered-muted p-3 text-recovered text-[11px]"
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
              ? 'border-survived-border bg-survived-muted text-survived'
              : 'border-recovered-border bg-recovered-muted text-recovered'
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

      <div className="review-tabs" aria-label="Review views">
        {tabs.map((t) => (
          <button
            key={t.id}
            type="button"
            data-testid={`review-tab-${t.id}`}
            ref={t.id === 'triage' ? triageTab : undefined}
            onClick={() => setTab(t.id)}
            aria-pressed={tab === t.id}
          >
            {t.label}
          </button>
        ))}
      </div>

      {tab === 'evidence' ? (
        <div className="review-evidence" data-testid="review-evidence">
          {frozen && <div className="review-chart-heading">
            <div>
              <h3>{detectorName(primary)} scores</h3>
              <p>Markers show raw flags. Unscored minutes appear as gaps.</p>
            </div>
            {services.length > 0 && <label className="review-service">
              Service <select value={service} onChange={event => {
                setSelectedService(event.target.value);
                setTimelineTime(undefined);
              }}>
                {services.map(name => <option key={name}>{name}</option>)}
              </select>
            </label>}
          </div>}
          <AnomalyTimelineGraph key={`${service}:${timelineTime ?? ''}`} points={frozen ? frozenTimeline : review.timeline}
            highlightCluster={selectedCluster} initialInspectedTime={timelineTime} />
          {!frozen && <div className="overflow-x-auto rounded border border-industrial-800">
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
          </div>}
        </div>
      ) : null}

      {tab === 'triage' && frozen && <div className="review-triage" data-testid="review-triage">
        <section className="review-section" aria-labelledby="frozen-gatekeeper-heading">
          <h3 id="frozen-gatekeeper-heading">Gatekeeper</h3>
          {!advisor ? <p className="review-note">Gatekeeper not evaluated yet.</p> : <>
            <p className="review-note">{s.gatekeeper_line}</p>
            {review.gatekeeper.length === 0 ? <p className="review-note">No gatekeeper candidates.</p> : (
              <div className="review-table-wrap">
                <table className="w-full text-left">
                  <caption className="sr-only">Gatekeeper decisions</caption>
                  <thead className="bg-industrial-950">
                    <tr>
                      <th scope="col" className="p-2">Service</th>
                      <th scope="col" className="p-2">Decision</th>
                      <th scope="col" className="p-2 whitespace-nowrap">Episodes/h</th>
                      <th scope="col" className="p-2">Severity</th>
                      <th scope="col" className="p-2">Reason</th>
                    </tr>
                  </thead>
                  <tbody>
                    {review.gatekeeper.map((g) => (
                      <tr key={g.cluster} className="border-t border-industrial-800 align-top">
                        <td className="p-2">
                          <button type="button" className="review-inspect-link text-left" onClick={() => showAnomalyDetail(Number(g.cluster))}>
                            {g.service === '_system' ? 'System-wide / unattributed' : g.service}
                          </button>
                        </td>
                        <td className="p-2">{g.verdict}{g.downstream && <> · {g.downstream}</>}</td>
                        <td className="p-2">{g.frequency}</td>
                        <td className="p-2">{g.severity}</td>
                        <td className="p-2">{g.rationale || '—'}{g.actionability_reason && <div>{g.actionability_reason}</div>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>}
        </section>
        <section className="review-decision" aria-label="Frozen pilot review">
          <div>
            <h3>Model decision</h3>
            <p className="review-primary-name">{detectorName(frozen.primary_detector)}</p>
            <p>Primary flags · Frozen detector pilot</p>
          </div>
          <dl className="review-coverage">
            <div><dt>Coverage</dt><dd>{(frozen.coverage_ratio * 100).toFixed(1)}%</dd></div>
            <div><dt>Scoreable</dt><dd>{frozen.scoreable_rows}</dd></div>
            <div><dt>Unscored</dt><dd>{frozen.unknown_rows}</dd></div>
          </dl>
          <div className="review-model-notes">
            <p><strong>Bundle</strong> <code>{frozen.bundle}</code></p>
            <p>Owner pilot reference on workload grounds. Switching {frozen.switching_status.toLowerCase().replace(/_/g, ' ')}.</p>
          </div>
        </section>

        <section className="review-section">
          <h3>Detector agreement</h3>
          <div className="review-table-wrap"><table className="review-agreement">
            <caption>Raw flags and pairwise overlap counts</caption>
            <thead><tr><th scope="col">Detector</th><th scope="col">Flagged</th>{frozen.agreement.map(row => <th scope="col" key={row.detector}>{detectorName(row.detector)}</th>)}</tr></thead>
            <tbody>{frozen.agreement.map(row => <tr key={row.detector} className={row.detector === primary ? 'review-primary-row' : undefined}>
              <th scope="row">{detectorName(row.detector)}{row.detector === primary ? ' (primary)' : ''}</th>
              <td>{inspectDetectorFlags(row.flagged, row.detector)}</td>
              {frozen.agreement.map(other => <td key={other.detector}>
                {row.detector === other.detector ? row.overlap[other.detector]
                  : inspectDetectorFlags(row.overlap[other.detector], row.detector, other.detector)}
              </td>)}
            </tr>)}</tbody>
          </table></div>
          <p className="review-note">Overlap across {frozen.scoreable_rows} scoreable service-minute rows. Unscored rows are excluded.</p>
          <p className="review-note">{frozen.flagged_row_definition}</p>
        </section>

        <div className="review-breakdown">
          <section className="review-section">
            <h3>{frozen.clustering.label || 'Groups (k=2, exploratory)'}</h3>
            <p className="review-note" role="status">{frozen.clustering.status === 'skipped' ? 'Clustering skipped. ' : ''}{frozen.clustering.reason}</p>
            {frozen.clustering.groups.length > 0 && <ul className="review-breakdown-list">
              {frozen.clustering.groups.map(group => <li key={group.cluster_id}>
                <div><strong>Group {group.cluster_id + 1}</strong><span>{group.services.join(', ')}</span></div>
                {frozenRows.length > 0 ? <button type="button" className="review-inspect-link"
                  aria-label={`Inspect Group ${group.cluster_id + 1}, ${group.rows} flagged rows`}
                  onClick={event => inspect(`Group ${group.cluster_id + 1} members`,
                    row => row.cluster_id === group.cluster_id, event.currentTarget)}>
                  {group.rows} flagged
                </button> : <strong>{group.rows} flagged</strong>}
              </li>)}
            </ul>}
          </section>
          {services.length > 0 && <section className="review-section">
            <h3>Flags by service</h3>
            <ul className="review-breakdown-list">
              {services.map(name => {
                const rows = frozenRows.filter(row => row.service === name);
                const flagged = rows.filter(row => row.detectors[primary]?.flagged === true).length;
                const unknown = rows.filter(row => row.detectors[primary]?.score == null).length;
                return <li key={name}>
                  <strong>{name}</strong><span>{flagged > 0 ? <button type="button" className="review-inspect-link"
                    aria-label={`Inspect ${name}, ${flagged} flagged rows`}
                    onClick={event => inspect(`${name} primary flags`, row =>
                      row.service === name && row.detectors[primary]?.flagged === true, event.currentTarget)}>
                    {flagged} flagged
                  </button> : <><strong>0</strong> flagged</>} · {unknown} unscored</span>
                </li>;
              })}
            </ul>
          </section>}
        </div>

        {inspection && <section className="review-section" aria-labelledby={inspectionHeadingId}>
          <div className="review-chart-heading">
            <h3 id={inspectionHeadingId} ref={inspectionHeading} tabIndex={-1}>{inspection.title}</h3>
            <button type="button" className="ui-button" onClick={() => {
              setInspection(undefined);
              (inspectionTrigger.current?.isConnected ? inspectionTrigger.current : triageTab.current)?.focus();
            }}>Close details</button>
          </div>
          {inspection.rows.length > 0 ? <>
            <div className="review-table-wrap"><table className="review-agreement">
              <caption>Detector scores and flags. Select a minute to open the Evidence timeline.</caption>
              <thead><tr>
                <th scope="col">Minute start (UTC)</th><th scope="col">Service</th><th scope="col">Group</th>
                {frozen.agreement.map(({ detector }) => <th scope="col" key={detector}>{detectorName(detector)}</th>)}
              </tr></thead>
              <tbody>
                {inspection.rows.slice(inspectionPage * inspectionPageSize, (inspectionPage + 1) * inspectionPageSize).map(row => {
                  const time = new Date(row.bin_start * 1000).toISOString();
                  return <tr key={`${row.service}-${row.bin_start}`}>
                    <th scope="row"><button type="button" className="review-inspect-link whitespace-nowrap"
                      onClick={() => {
                        setSelectedService(row.service);
                        setTimelineTime(time);
                        setTab('evidence');
                      }}>{time.slice(0, 16).replace('T', ' ')}</button></th>
                    <td>{row.service}</td>
                    <td>{row.cluster_id == null ? '—' : row.cluster_id + 1}</td>
                    {frozen.agreement.map(({ detector }) => {
                      const reading = row.detectors[detector];
                      return <td key={detector} className="whitespace-nowrap">
                        {reading?.score == null ? 'Unscored' : `${reading.score.toFixed(3)} · ${reading.flagged ? 'Flagged' : 'Clear'}`}
                      </td>;
                    })}
                  </tr>;
                })}
              </tbody>
            </table></div>
            <div className="review-chart-heading">
              <p role="status">{inspectionPage * inspectionPageSize + 1}–{Math.min((inspectionPage + 1) * inspectionPageSize, inspection.rows.length)} of {inspection.rows.length} rows</p>
              {inspection.rows.length > inspectionPageSize && <div className="review-actions">
                <button type="button" className="ui-button" disabled={inspectionPage === 0}
                  onClick={() => setInspectionPage(page => page - 1)}>Previous</button>
                <button type="button" className="ui-button" disabled={(inspectionPage + 1) * inspectionPageSize >= inspection.rows.length}
                  onClick={() => setInspectionPage(page => page + 1)}>Next</button>
              </div>}
            </div>
          </> : <p className="review-note">No matching rows in this review.</p>}
        </section>}

        <section className="review-section review-limitations">
          <h3>Pilot limitations</h3>
          <p>{frozen.limits}</p>
          <p>{frozen.selection_status}</p>
          <details><summary>Artifact pins</summary><p className="break-all">Approval {frozen.approval_sha256}</p><p className="break-all">Manifest {frozen.manifest_sha256}</p></details>
        </section>
      </div>}
      {tab === 'triage' && (!frozen || advisor) ? (
        <div className="space-y-3" data-testid={frozen ? undefined : 'review-triage'}>
          {!frozen && <div className="overflow-x-auto rounded border border-industrial-800">
            <table className="w-full text-left">
              <thead className="bg-industrial-950 text-[10px] uppercase text-zinc-500">
                <tr>
                  <th className="px-2 py-1.5">Cluster</th>
                  <th className="px-2 py-1.5">Gatekeeper</th>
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
          </div>}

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
                      <td className="px-2 py-1.5 text-zinc-300">{result.status}</td>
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
              A scenario becomes KNOWN from a run's verdict: Mark KNOWN, or Add to Catalog.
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
                <th className="px-2 py-1.5">{advisor ? 'Status' : 'Confidence'}</th>
                <th className="px-2 py-1.5">Action</th>
              </tr>
            </thead>
            <tbody>
              {review.scenarios.length === 0 ? (
                <tr>
                  <td colSpan={4} className="px-2 py-3 text-zinc-500">
                    {frozen ? 'Frozen analysis does not stage scenarios automatically. Use Generate scenarios or choose from the Library.'
                      : 'No scenarios generated. See Triage for Gatekeeper and descriptions.'}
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
                          `SCI: ${sc.sci != null ? sc.sci.toFixed(3) : '—'}  ${
                            advisor ? 'unvalidated draft' : `Confidence: ${sc.confidence?.toFixed(2) ?? '—'}`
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
                      {advisor ? 'unvalidated draft' : (sc.confidence?.toFixed(2) ?? '—')}
                    </td>
                    <td className="px-2 py-1.5">
                      {onApproveScenario && !advisor ? (
                        <button
                          type="button"
                          className="rounded border border-cyan-700 bg-cyan-700 px-2 py-0.5 text-white"
                          onClick={(e) => {
                            e.stopPropagation();
                            onApproveScenario(sc);
                          }}
                        >
                          Review
                        </button>
                      ) : (
                        <span className="text-zinc-600">{advisor ? 'Blocked draft · see Pending approvals' : 'use HITL queue'}</span>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      ) : null}

      {(!frozen || advisor) && <pre
        className="min-h-[6rem] whitespace-pre-wrap rounded border border-industrial-800 bg-industrial-950 p-3 text-[11px] text-zinc-300"
        data-testid="review-detail"
      >
        {detail || 'Select a row to inspect its details.'}
      </pre>}
    </div>
  );
};
