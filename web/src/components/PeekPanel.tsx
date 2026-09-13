import React, { ReactNode, useEffect } from 'react';
import { X } from 'lucide-react';

export interface PeekPanelProps {
  isOpen: boolean;
  onClose: () => void;
  title: string;
  badge?: {
    text: string;
    variant: 'neutral' | 'success' | 'warning' | 'danger';
  };
  children: ReactNode;
  width?: 'md' | 'lg' | 'xl';
}

const WIDTH_CLASSES = {
  md: 'max-w-md',
  lg: 'max-w-xl',
  xl: 'max-w-3xl',
};

const BADGE_VARIANTS = {
  neutral: 'bg-zinc-800 text-zinc-300 border-zinc-700',
  success: 'bg-emerald-950/60 text-emerald-300 border-emerald-800',
  warning: 'bg-amber-950/60 text-amber-300 border-amber-800',
  danger: 'bg-rose-950/60 text-rose-300 border-rose-800',
};

export const PeekPanel: React.FC<PeekPanelProps> = ({
  isOpen,
  onClose,
  title,
  badge,
  children,
  width = 'lg',
}) => {
  useEffect(() => {
    if (!isOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/40 backdrop-blur-sm"
      role="presentation"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={`flex h-full w-full ${WIDTH_CLASSES[width]} flex-col border-l border-industrial-800 bg-industrial-900 shadow-2xl`}
      >
        <div className="flex items-center justify-between border-b border-industrial-800 bg-industrial-950/60 p-4">
          <div className="flex items-center gap-2.5">
            <h3 className="text-sm font-semibold tracking-wide text-zinc-100">{title}</h3>
            {badge && (
              <span
                className={`rounded border px-2 py-0.5 font-mono text-xs ${BADGE_VARIANTS[badge.variant]}`}
              >
                {badge.text}
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-zinc-400 transition-colors hover:bg-industrial-800 hover:text-zinc-100"
            title="Close drawer (Esc)"
            aria-label="Close"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="flex-1 space-y-4 overflow-y-auto p-4">{children}</div>
      </aside>
    </div>
  );
};
