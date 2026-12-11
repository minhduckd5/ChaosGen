export interface VerdictCheck {
  id: string;
  check_type: string;
  passed: boolean;
  required: boolean;
  observed?: number | null;
  threshold?: number | null;
  op?: string | null;
  message: string;
  inconclusive?: boolean;
}

export interface VerdictReport {
  verdict?: string;
  claim?: string;
  rationale?: string;
  checks?: VerdictCheck[];
  experiment_name?: string | null;
  evaluated_at?: string | null;
  run_id?: string | null;
  metadata?: Record<string, unknown>;
  presentation?: {
    status_label: string;
    headline: string;
    improvement_notes: string[];
  };
}

export type VerdictTone = 'success' | 'warning' | 'danger' | 'neutral';

// MODIFIED: resolve the persisted run outcome before assigning a semantic color.
export function verdictDisplay(report: VerdictReport): { label: string; tone: VerdictTone } {
  if (report.metadata?.run_outcome === 'ABORTED') {
    return { label: 'ABORTED', tone: 'warning' }; // an abort rule or the operator's HALT: no answer, never a verdict
  }
  if (report.metadata?.run_outcome === 'INCONCLUSIVE' || report.verdict?.toUpperCase() === 'INCONCLUSIVE') {
    // a stopped client, or a step that was measured, is already an effect: "no effect observed" would contradict it
    const measured = Array.isArray(report.metadata?.measured_steps) && report.metadata.measured_steps.length > 0;
    const effect = report.metadata?.client_stopped || measured ? undefined : verdictEffect(report)?.status;
    const label = effect === 'none' ? 'NO EFFECT OBSERVED' : effect === 'not_measured' ? 'EFFECT NOT MEASURED' : 'INCONCLUSIVE';
    return { label, tone: 'warning' };
  }
  const verdict = report.verdict?.toUpperCase();
  if (verdict === 'PASS') {
    if (!report.checks?.length) {
      return { label: 'UNVERIFIED', tone: 'warning' };
    }
    return { label: report.presentation?.status_label || 'PASS', tone: 'success' };
  }
  if (verdict === 'FAIL' || verdict === 'PARTIAL') { // PARTIAL: records written before 2026-12-11
    return { label: report.presentation?.status_label || 'FAIL', tone: 'danger' };
  }
  return { label: 'UNKNOWN', tone: 'neutral' };
}

export function verdictEffect(report: VerdictReport): { status: string; detail: string } | null {
  return (report.metadata?.effect as { status: string; detail: string } | null | undefined) ?? null;
}

export function verdictRunId(report: VerdictReport): string | null {
  const candidate = report.run_id ?? report.metadata?.run_id;
  return typeof candidate === 'string' && candidate.trim() ? candidate : null;
}
