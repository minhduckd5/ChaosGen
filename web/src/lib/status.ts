import type { LucideIcon } from 'lucide-react';
import { CircleAlert, CircleCheck, CircleDashed, CircleDot, CircleMinus, Clock, Hand, OctagonX, RotateCcw } from 'lucide-react';
import { runOutcome, type RunOutcome } from './runOutcome';
import { verdictDisplay, type VerdictReport } from './verdict';

/**
 * One status language for the whole UI (Carbon: icon + shape + colour + label, never colour alone).
 * Roles map to --s-<role>-* tokens; five meanings, not one colour per outcome:
 * held up, caution, broke, in progress / waiting, and no answer.
 */
export type StatusRole = 'survived' | 'recovered' | 'collapsed' | 'running' | 'pending' | 'neutral';

export interface Status {
  role: StatusRole;
  icon: LucideIcon;
  label: string;
}

export const ROLE_ICON: Record<StatusRole, LucideIcon> = {
  survived: CircleCheck,
  recovered: RotateCcw,
  collapsed: OctagonX,
  running: CircleDot,
  pending: Clock,
  neutral: CircleDashed,
};

/** Muted fill + border + text of a role, for pills and cells. Full class names so Tailwind keeps them. */
export const ROLE_FILL: Record<StatusRole, string> = {
  survived: 'border-survived-border bg-survived-muted text-survived',
  recovered: 'border-recovered-border bg-recovered-muted text-recovered',
  collapsed: 'border-collapsed-border bg-collapsed-muted text-collapsed',
  running: 'border-running-border bg-running-muted text-running',
  pending: 'border-pending-border bg-pending-muted text-pending',
  neutral: 'border-neutral-border bg-neutral-muted text-neutral',
};

export const ROLE_TEXT: Record<StatusRole, string> = {
  survived: 'text-survived',
  recovered: 'text-recovered',
  collapsed: 'text-collapsed',
  running: 'text-running',
  pending: 'text-pending',
  neutral: 'text-neutral',
};

const status = (role: StatusRole, label: string, icon: LucideIcon = ROLE_ICON[role]): Status => ({ role, icon, label });

/** Resilience class from the backend, shown as what users felt. The stored values and role token names are kept
 *  (resilient -> UNAFFECTED, collapsed -> STILL AFFECTED; renamed for display on 2026-12-13, logic unchanged). */
export function resilienceStatus(cls: string | null | undefined): Status {
  switch (cls) {
    case 'resilient': return status('survived', 'UNAFFECTED');
    case 'recovered': return status('recovered', 'RECOVERED');
    case 'collapsed': return status('collapsed', 'STILL AFFECTED');
    case 'untested': return status('neutral', 'UNTESTED');
    case 'not_judged': return status('pending', 'RESILIENCE PENDING');
    default: return status('neutral', 'RESILIENCE NOT RATED');
  }
}

/** A run's outcome: did the fault run and the checks hold. Not the same as users unaffected (see resilienceStatus). */
export function runOutcomeStatus(outcome: RunOutcome): Status {
  switch (outcome) {
    case 'pass': return status('survived', 'PASS');
    case 'fail': return status('collapsed', 'FAIL');
    case 'aborted': return status('recovered', 'ABORTED', Hand);
    case 'running': return status('running', 'RUNNING');
    case 'unjudged': return status('pending', 'NOT JUDGED');
    case 'error': return status('neutral', 'ERROR', CircleAlert);
    case 'inconclusive': return status('neutral', 'INCONCLUSIVE');
    default: return status('neutral', 'UNKNOWN');
  }
}

/** A raw outcome string from a saved record (PASS, ABORTED, NOT_RUN, ...): role and icon from the mapping, text kept as recorded. */
export function outcomeTextStatus(raw: string): Status {
  if (raw.toUpperCase() === 'NOT_RUN') return status('neutral', raw, CircleMinus);
  return { ...runOutcomeStatus(runOutcome({ outcome: raw, status: raw, halted: false })), label: raw };
}

const NO_ANSWER = new Set(['INCONCLUSIVE', 'NO EFFECT OBSERVED', 'EFFECT NOT MEASURED', 'UNVERIFIED', 'UNKNOWN']);

/** The verdict record's own status, labelled as verdictDisplay labels it. */
export function verdictStatus(report: VerdictReport): Status {
  const { label, tone } = verdictDisplay(report);
  if (NO_ANSWER.has(label)) return status('neutral', label);
  if (tone === 'success') return status('survived', label);
  if (tone === 'danger') return status('collapsed', label);
  if (tone === 'warning') return status('recovered', label, CircleAlert);
  return status('neutral', label);
}
