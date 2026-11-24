import React, { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Boxes } from 'lucide-react';
import { api } from '../lib/api';

type ModuleRow = {
  name: string;
  actions: string[];
  status: Record<string, unknown>;
};

export const ModulesPage: React.FC = () => {
  const [selected, setSelected] = useState<string | null>(null);
  const { data, isLoading, error } = useQuery({
    queryKey: ['modules'],
    queryFn: api.getModules,
  });

  const modules: ModuleRow[] = data?.modules || [];
  const active = useMemo(
    () => modules.find((m) => m.name === selected) || modules[0] || null,
    [modules, selected]
  );

  return (
    <div className="p-6 space-y-4 max-w-6xl mx-auto font-mono" data-testid="modules-page">
      <div>
        <div className="flex items-center gap-2">
          <Boxes className="w-5 h-5 text-violet-400" />
          <h1 className="text-lg font-bold text-zinc-100 tracking-tight">MODULES</h1>
        </div>
        <p className="text-xs text-zinc-500 mt-1">
          Registered chaos engineering tool integrations. Inventory of injectors — use Experiments to
          run, Evaluation to review outcomes.
        </p>
      </div>

      {isLoading ? (
        <p className="text-zinc-500 text-xs">Loading modules…</p>
      ) : error ? (
        <p className="text-rose-400 text-xs">{(error as Error).message}</p>
      ) : (
        <div className="grid lg:grid-cols-[1.4fr_1fr] gap-4 min-h-[28rem]">
          <div className="rounded-lg border border-industrial-800 overflow-hidden bg-industrial-900">
            <table className="w-full text-left text-xs">
              <thead className="bg-industrial-950 text-[10px] uppercase tracking-wider text-zinc-500">
                <tr>
                  <th className="px-3 py-2 w-20">Status</th>
                  <th className="px-3 py-2">Module Name</th>
                  <th className="px-3 py-2">Available Actions</th>
                </tr>
              </thead>
              <tbody>
                {modules.map((m) => {
                  const ok = m.status && (m.status as { success?: boolean }).success !== false;
                  return (
                    <tr
                      key={m.name}
                      data-testid={`module-row-${m.name}`}
                      onClick={() => setSelected(m.name)}
                      className={`border-t border-industrial-800 cursor-pointer hover:bg-industrial-950 ${
                        (active?.name || '') === m.name ? 'bg-industrial-950' : ''
                      }`}
                    >
                      <td className="px-3 py-2">
                        <span
                          className={`inline-flex items-center gap-1.5 ${
                            ok ? 'text-emerald-400' : 'text-amber-400'
                          }`}
                        >
                          <span className="w-1.5 h-1.5 rounded-full bg-current" />
                          idle
                        </span>
                      </td>
                      <td className="px-3 py-2 text-zinc-200">{m.name}</td>
                      <td className="px-3 py-2 text-zinc-500 truncate max-w-md">
                        {(m.actions || []).join(', ') || '—'}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div
            className="rounded-lg border border-industrial-800 bg-industrial-900 p-4 space-y-2"
            data-testid="module-detail"
          >
            <div className="text-[10px] uppercase tracking-wider text-zinc-500 font-semibold">
              Module Detail
            </div>
            {active ? (
              <pre className="whitespace-pre-wrap text-[11px] text-zinc-300 leading-relaxed">
                {`Module: ${active.name}\nActions (${active.actions.length}):\n${
                  active.actions.length
                    ? active.actions.map((a) => `  - ${a}`).join('\n')
                    : '  —'
                }`}
              </pre>
            ) : (
              <p className="text-zinc-500 text-xs">Select a module.</p>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
