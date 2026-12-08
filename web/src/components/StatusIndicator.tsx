import { ROLE_FILL, ROLE_TEXT, type Status } from '../lib/status';

interface Props {
  status: Status;
  /** full: icon + label in a pill (headers, detail). compact: icon + label as plain text (tables, lists). icon: icon only, label kept for assistive tech and tooltip. */
  variant?: 'full' | 'compact' | 'icon';
  title?: string;
  testId?: string;
  className?: string;
}

/** Status shown by icon shape + colour + label, so it reads without colour (grayscale, colour blindness). */
export function StatusIndicator({ status, variant = 'full', title, testId, className = '' }: Props) {
  const Icon = status.icon;
  const pulse = status.role === 'running' ? 'motion-safe:animate-pulse' : '';
  if (variant === 'icon') {
    return (
      <span role="img" aria-label={status.label} title={title ?? status.label} data-testid={testId} data-role={status.role}
        className={`inline-flex ${ROLE_TEXT[status.role]} ${className}`}>
        <Icon aria-hidden="true" className={`h-3.5 w-3.5 ${pulse}`} />
      </span>
    );
  }
  if (variant === 'compact') {
    return (
      <span title={title} data-testid={testId} data-role={status.role}
        className={`inline-flex items-center gap-1.5 font-medium ${ROLE_TEXT[status.role]} ${className}`}>
        <Icon aria-hidden="true" className={`h-3.5 w-3.5 shrink-0 ${pulse}`} />
        {status.label}
      </span>
    );
  }
  return (
    <span title={title} data-testid={testId} data-role={status.role}
      className={`inline-flex items-center gap-1.5 rounded-control border px-2.5 py-1 text-xs font-semibold ${ROLE_FILL[status.role]} ${className}`}>
      <Icon aria-hidden="true" className={`h-4 w-4 shrink-0 ${pulse}`} />
      {status.label}
    </span>
  );
}
