import { useMutation, useQueryClient } from '@tanstack/react-query';
import { RefreshCw, Wrench } from 'lucide-react';
import { api } from '../lib/api';
import { ModulesPage } from './ModulesPage';

const yes = (value: boolean | null | undefined) => (value == null ? 'unknown' : value ? 'yes' : 'no');

/** Installed chaos tools on the execution profile and the faults each one enables. */
export function ToolsPage() {
  const queryClient = useQueryClient();
  // the Run builder reads this to mark faults whose tool is not installed
  const detect = useMutation({ mutationFn: api.detectTools, onSuccess: data => queryClient.setQueryData(['tools-detect'], data) });
  const found = detect.data;
  return (
    <div className="space-y-4" data-testid="tools-page">
      <section className="p-6 pb-0 max-w-6xl mx-auto font-mono space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <Wrench className="w-5 h-5 text-violet-400" />
          <h1 className="text-lg font-bold text-zinc-100 tracking-tight">TOOLS</h1>
          <button type="button" disabled={detect.isPending} onClick={() => detect.mutate()}
            className="ml-auto inline-flex items-center gap-1.5 px-3 py-1.5 rounded border border-industrial-700 text-xs text-zinc-200 disabled:opacity-40">
            <RefreshCw className="w-3.5 h-3.5" /> {detect.isPending ? 'Detecting…' : 'Detect on execution profile'}
          </button>
        </div>
        <p className="text-xs text-zinc-500">
          Reads the cluster CRDs and the Chaos Mesh controller only when you click. Nothing is changed.
        </p>
        {detect.error && <p role="alert" className="text-xs text-rose-400">{(detect.error as Error).message}</p>}
        {found && !found.reachable && <p role="alert" className="text-xs text-amber-300">{found.error}</p>}
        {found?.reachable && (
          <div className="grid md:grid-cols-2 gap-3 text-xs">
            <div className="rounded border border-industrial-800 bg-industrial-900 p-3 space-y-2" data-testid="tool-chaos-mesh">
              <div className="font-semibold text-zinc-100">
                Chaos Mesh · installed {yes(found.chaos_mesh?.installed)} · controller healthy {yes(found.chaos_mesh?.controller_healthy)}
              </div>
              <table className="w-full text-left">
                <thead className="text-zinc-500"><tr><th className="whitespace-nowrap pr-4">Kind</th><th className="pr-4">ChaosGen faults now</th><th>Also possible, not in ChaosGen yet</th></tr></thead>
                <tbody>{(found.chaos_mesh?.kinds || []).map(k => (
                  <tr key={k.kind} className="text-zinc-300 align-top">
                    <td className="whitespace-nowrap pr-4">{k.kind}</td><td className="pr-4">{k.faults.join(', ') || '—'}</td><td className="text-zinc-500">{k.also}</td>
                  </tr>))}
                </tbody>
              </table>
            </div>
            <div className="rounded border border-industrial-800 bg-industrial-900 p-3 space-y-1" data-testid="tool-litmus">
              <div className="font-semibold text-zinc-100">Litmus · installed {yes(found.litmus?.installed)}</div>
              <div className="text-zinc-500">
                {found.litmus?.crds.length ? found.litmus.crds.join(', ') : 'No Litmus CRDs found.'} ChaosGen does not run Litmus faults from the web yet.
              </div>
              <div className="text-zinc-500 pt-2">Profile: <span className="text-cyan-300">{found.profile || '—'}</span></div>
            </div>
          </div>
        )}
      </section>
      <ModulesPage />
    </div>
  );
}
