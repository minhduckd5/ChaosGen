import { OctagonAlert } from 'lucide-react';

/** EMERGENCY HALT. A safety control says why it is unavailable instead of only looking faded. */
export function HaltButton({ active, busy, onClick }: { active: boolean; busy: boolean; onClick: () => void }) {
  return (
    <div className="flex flex-col items-end gap-1">
      <button
        type="button"
        onClick={onClick}
        disabled={busy || !active}
        aria-describedby="halt-state"
        className={active
          ? 'flex items-center gap-2 rounded-control bg-collapsed-solid px-5 py-2 text-xs font-bold text-collapsed-on shadow-e2 transition hover:opacity-90 active:scale-95 disabled:cursor-wait'
          : 'flex cursor-not-allowed items-center gap-2 rounded-control border border-collapsed-border px-5 py-2 text-xs font-bold text-collapsed'}
      >
        <OctagonAlert aria-hidden="true" className="h-4 w-4" />
        EMERGENCY HALT
      </button>
      <span id="halt-state" className="text-[11px] text-zinc-500">
        {active ? 'Stops the active run and reverts its faults' : 'No run in progress, nothing to halt'}
      </span>
    </div>
  );
}
