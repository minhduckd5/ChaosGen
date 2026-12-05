import React, { useEffect, useId, useRef, useState } from 'react';
import { AlertTriangle, OctagonAlert, X } from 'lucide-react';

export type ConfirmDialogMode = 'primary' | 'danger';

export interface ConfirmDialogProps {
  open: boolean;
  mode?: ConfirmDialogMode;
  title: string;
  description: string;
  confirmLabel: string;
  cancelLabel?: string;
  /** When mode=primary, require checkbox before confirm */
  requireArm?: boolean;
  armLabel?: string;
  /** Danger mode: optional scope choices (value shown to API) */
  scopeOptions?: { value: string; label: string }[];
  defaultScope?: string;
  confirmDisabled?: boolean;
  onConfirm: (scope?: string) => void;
  onCancel: () => void;
}

export const ConfirmDialog: React.FC<ConfirmDialogProps> = ({
  open,
  mode = 'primary',
  title,
  description,
  confirmLabel,
  cancelLabel = 'Cancel',
  requireArm = mode === 'primary',
  armLabel = 'I verify blast radius, target namespace, and rollback readiness.',
  scopeOptions,
  defaultScope,
  confirmDisabled = false,
  onConfirm,
  onCancel,
}) => {
  const titleId = useId();
  const descId = useId();
  const confirmRef = useRef<HTMLButtonElement>(null);
  const [armed, setArmed] = useState(false);
  const [scope, setScope] = useState(defaultScope || scopeOptions?.[0]?.value || 'global');
  const cancelRef = useRef(onCancel);
  cancelRef.current = onCancel;

  // Reset only on opening: callers pass new arrays and callbacks on every status poll.
  useEffect(() => {
    if (!open) return;
    setArmed(false);
    setScope(defaultScope || scopeOptions?.[0]?.value || 'global');
    const t = window.setTimeout(() => confirmRef.current?.focus(), 0);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') cancelRef.current();
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.clearTimeout(t);
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);

  if (!open) return null;

  const isDanger = mode === 'danger';
  const canConfirm =
    !confirmDisabled && (!requireArm || armed) && !(isDanger && scopeOptions && !scope);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-scrim/80 p-4 backdrop-blur-sm"
      role="presentation"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onCancel();
      }}
    >
      <div
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descId}
        className={`w-full max-w-lg rounded-lg border-2 bg-industrial-900 p-6 font-mono shadow-2xl space-y-4 ${
          isDanger ? 'border-rose-500' : 'border-amber-500'
        }`}
      >
        <div className="flex items-start justify-between gap-3">
          <div
            className={`flex items-center gap-3 ${isDanger ? 'text-rose-400' : 'text-amber-400'}`}
          >
            {isDanger ? (
              <OctagonAlert aria-hidden="true" className="h-8 w-8 shrink-0" />
            ) : (
              <AlertTriangle className="h-8 w-8 shrink-0" />
            )}
            <div>
              <h3 id={titleId} className="text-base font-bold uppercase tracking-wider text-zinc-100">
                {title}
              </h3>
              <p id={descId} className={`text-xs ${isDanger ? 'text-rose-300' : 'text-amber-300'}`}>
                {description}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onCancel}
            className="rounded p-1 text-zinc-500 hover:bg-industrial-800 hover:text-zinc-200"
            aria-label="Close dialog"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {isDanger && scopeOptions && scopeOptions.length > 0 && (
          <fieldset className="space-y-2 rounded border border-industrial-800 bg-industrial-950 p-3 text-xs">
            <legend className="px-1 text-zinc-400">HALT scope (recorded; FSM remains single-run)</legend>
            {scopeOptions.map((opt) => (
              <label key={opt.value} className="flex cursor-pointer items-center gap-2 text-zinc-200">
                <input
                  type="radio"
                  name="halt-scope"
                  value={opt.value}
                  checked={scope === opt.value}
                  onChange={() => setScope(opt.value)}
                  className="border-collapsed-border text-collapsed-solid focus-visible:ring-2 focus-visible:ring-cyan-500"
                />
                <span>{opt.label}</span>
              </label>
            ))}
          </fieldset>
        )}

        {requireArm && (
          <label
            className={`flex cursor-pointer items-start gap-3 rounded border p-3 text-xs ${
              isDanger
                ? 'border-rose-900 bg-rose-950/40 text-rose-200'
                : 'border-amber-900 bg-amber-950/40 text-amber-200'
            }`}
          >
            <input
              type="checkbox"
              checked={armed}
              onChange={(e) => setArmed(e.target.checked)}
              className="mt-0.5 h-4 w-4 rounded border-industrial-600 bg-industrial-900 text-cyan-600 focus-visible:ring-2 focus-visible:ring-cyan-500"
            />
            <span>{armLabel}</span>
          </label>
        )}

        <div className="flex items-center justify-end gap-3 pt-1">
          <button
            type="button"
            onClick={onCancel}
            className="rounded bg-industrial-800 px-4 py-2 text-xs text-zinc-300 transition hover:bg-industrial-700"
          >
            {cancelLabel}
          </button>
          <button
            ref={confirmRef}
            type="button"
            disabled={!canConfirm}
            onClick={() => onConfirm(isDanger ? scope : undefined)}
            className={`rounded px-5 py-2 text-xs font-bold text-white shadow-lg transition disabled:opacity-60 ${
              isDanger
                ? 'bg-rose-600 hover:bg-rose-500 shadow-rose-900/40'
                : 'bg-emerald-600 hover:bg-emerald-500'
            }`}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
};
