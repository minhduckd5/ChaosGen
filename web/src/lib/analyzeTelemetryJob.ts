/** QueryClient-backed Analyze job — survives Telemetry route unmount. */

export const ANALYZE_MUTATION_KEY = ['analyze-telemetry'] as const;
export const ANALYZE_UI_KEY = ['analyze-telemetry-ui'] as const;

export type AnalyzeUiState = {
  phase: 'idle' | 'running' | 'success' | 'error' | 'conflict';
  outcome?: string | null;
  error?: string | null;
  replaceConfirmNeeded?: boolean;
  /** Last pipeline progress breadcrumb (debug OUTPUT). */
  progress?: string | null;
};

export const ANALYZE_UI_IDLE: AnalyzeUiState = { phase: 'idle' };

export type AnalyzeTelemetryResult = {
  analyzed: boolean;
  metric_series: number;
  log_streams: number;
  anomalies_found: number;
  generated_experiments_count: number;
  replaced_unapproved_count: number;
  review?: import('./analyzeReview').AnalyzeReview;
  candidate_details?: {
    selection?: { bundle_id: string; reason: string; profile: string };
    unknown_entities?: string[];
  };
};

export function formatAnalyzeOutcome(
  res: AnalyzeTelemetryResult,
  pinLabel: string
): string {
  const queued = res.generated_experiments_count ?? 0;
  const anomalies = res.anomalies_found ?? 0;
  if (queued === 0) {
    return (
      `No experiments queued (anomalies=${anomalies}, metric_series=${res.metric_series ?? 0}, ` +
      `log_streams=${res.log_streams ?? 0}). Check Prom/Loki on Lab Profile and lookback window.`
    );
  }
  return (
    `Queued ${queued} experiment(s) from ${anomalies} anomal(ies). ` +
    `Pins use Active Connect (${pinLabel}).`
  );
}
