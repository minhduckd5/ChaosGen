/** QueryClient-backed Analyze job — survives Telemetry route unmount. */
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { AnalyzeReview } from './analyzeReview';

export const ANALYZE_MUTATION_KEY = ['analyze-telemetry'] as const;
export const ANALYZE_UI_KEY = ['analyze-telemetry-ui'] as const;
export const CAPTURE_UI_KEY = ['analyze-capture-ui'] as const;
export const CAPTURE_RESULT_KEY = ['analyze-capture-result'] as const;
export const CAPTURE_REFUSAL_KEY = ['analyze-capture-refusal'] as const;
export const CAPTURE_MUTATION_KEY = [...ANALYZE_MUTATION_KEY, 'capture'] as const;

export function useAnalysisState<T>(key: readonly string[], initial: T): T {
  const client = useQueryClient();
  return useQuery({ queryKey: key, queryFn: async () => client.getQueryData<T>(key) ?? initial,
    staleTime: Infinity, gcTime: 30 * 60_000,
    initialData: () => client.getQueryData<T>(key) ?? initial }).data ?? initial;
}

export type AnalyzeUiState = {
  phase: 'idle' | 'running' | 'success' | 'error' | 'conflict';
  outcome?: string | null;
  error?: string | null;
  replaceConfirmNeeded?: boolean;
  /** Last pipeline progress breadcrumb (debug OUTPUT). */
  progress?: string | null;
};

export const ANALYZE_UI_IDLE: AnalyzeUiState = { phase: 'idle' };

export type LiveModel = { label: string; path: string; group?: 'candidate' | 'research'; reason?: string };
export type LiveModelCatalog = { models: LiveModel[]; default_model_configured?: boolean };

export type AnalyzeTelemetryResult = {
  live_model_decision?: AnalyzeReview['live_model_decision'];
  synthetic_demo?: boolean;
  analysis_mode?: 'adaptive' | 'selected' | 'frozen';
  capture?: { filename: string; analyzed_at: string };
  analyzed: boolean;
  metric_series: number;
  log_streams: number;
  anomalies_found: number;
  generated_experiments_count: number;
  replaced_unapproved_count: number;
  review?: import('./analyzeReview').AnalyzeReview;
  candidate_details?: {
    stage?: string;
    selection?: { bundle_id: string; reason: string; profile: string };
    unknown_entities?: string[];
  };
};

export function liveCatalogSummary(catalog?: LiveModelCatalog): string {
  if (!catalog) return 'Model catalog unavailable.';
  const models = catalog.models.filter(model => model.path);
  const candidates = models.filter(model => model.group === 'candidate').length;
  const reasons = [...new Set(models.filter(model => model.group !== 'candidate')
    .map(model => model.reason || 'Compatibility metadata unavailable'))];
  return `${candidates} of ${models.length} models qualify for the live dropdown.${reasons.length ? ` ${reasons.join('. ')}.` : ''}`;
}

export function reviewWithModelDecision(result: AnalyzeTelemetryResult, liveCatalog?: string): AnalyzeReview | undefined {
  if (!result.review) return undefined;
  const review = { ...result.review, analysis_mode: result.analysis_mode, source_capture: result.capture, synthetic_demo: result.synthetic_demo };
  if (result.live_model_decision) return { ...review, live_model_decision: result.live_model_decision };
  if (liveCatalog !== undefined) {
    const summary = review.summary;
    const effective = summary.model_effective;
    const fitted = effective === 'dynamic_fit';
    const model = effective && effective !== 'not_run' && !fitted ? effective : null;
    return { ...review, live_model_decision: {
      mode: fitted ? 'Fit on this run' : model ? 'Selected model' : 'No model reported',
      model,
      reason: summary.model_fallback_reason || (fitted ? 'No saved model was used. Exploratory fit on this run’s telemetry.'
        : model ? 'The backend scored with the requested or configured model.' : 'The backend reported no effective model.'),
      catalog: liveCatalog,
    } };
  }
  if (!result.candidate_details?.selection) return review;
  const coverage = result.review.summary.telemetry_quality?.coverage_ratio;
  return { ...review, model_decision: { ...result.candidate_details.selection,
    coverage_ratio: typeof coverage === 'number' && Number.isFinite(coverage) && coverage >= 0 && coverage <= 1 ? coverage : null,
    unknown_entities: result.candidate_details.unknown_entities ?? [] } };
}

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
    `Pins use execution profile (${pinLabel}).`
  );
}
