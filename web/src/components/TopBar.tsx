import { outcomeLabel, runOutcome } from '../lib/runOutcome';
import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Activity, Radio, MessageSquare, UserCheck } from 'lucide-react';
import { api, getStoredOperator, setStoredOperator } from '../lib/api';
import { Button } from './AnalyzePrimitives';
import { SYNTHETIC_DEMO } from '../demo/syntheticDemo';
import { hostRunName, runningHost, useQueueState } from '../lib/queue';

interface TopBarProps {
  onToggleDrawer: () => void;
  onToggleChat: () => void;
  streamConnected: boolean;
  sseStatus?: 'LIVE' | 'RECONNECTING' | 'DISCONNECTED';
  drawerOpen: boolean;
  chatOpen: boolean;
}
const words = (value: string) => value.toLowerCase().replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());

export const TopBar: React.FC<TopBarProps> = ({ onToggleDrawer, onToggleChat, streamConnected,
  sseStatus = 'DISCONNECTED', drawerOpen, chatOpen }) => {
  const [operator, setOperator] = useState(getStoredOperator());
  const [editingOperator, setEditingOperator] = useState(false);
  const [tempOperator, setTempOperator] = useState(operator);
  const { data: status } = useQuery({ queryKey: ['status'], queryFn: api.getStatus, refetchInterval: 2000 });
  const { data: history } = useQuery({ queryKey: ['history'], queryFn: api.getHistory, refetchInterval: 5000 });
  const { data: telemetry } = useQuery({ queryKey: ['telemetry-check'], queryFn: () => api.checkTelemetry(), refetchInterval: 15000 });
  const queue = useQueueState();
  const host = runningHost(queue);
  const connection = (connected?: boolean) => connected === undefined ? 'unknown' : connected ? 'connected' : 'disconnected';
  // a Bare Metal run leaves the Kubernetes orchestrator idle, so idle alone would hide a live fault
  const k8sBusy = !!status?.state && status.state !== 'idle';
  const state = host ? `${k8sBusy ? `${words(status!.state)} · ` : ''}Bare Metal running` : words(status?.state || 'unknown');
  return <header className="app-topbar">
    <div className="topbar-identity"><span className="topbar-mark"><Activity aria-hidden="true" size={16} /></span><span className="topbar-brand">Chaos<span>Gen</span></span>
      <div className="topbar-readouts">
        <span className="topbar-state" data-testid="topbar-state"
          title={host ? `Bare Metal run ${host.plan.run_id}: ${hostRunName(host)}` : undefined}>{state}</span>
        <span className="topbar-telemetry" title={`The Prometheus and Loki URLs in Settings: Prometheus ${connection(telemetry?.prometheus?.connected)}, Loki ${connection(telemetry?.loki?.connected)}. A system profile is read through its own source; test it in Settings > Connect.`}>
          Settings Prometheus: {connection(telemetry?.prometheus?.connected)} / Loki: {connection(telemetry?.loki?.connected)}
        </span>
        <span className="topbar-history">Last outcome: {(() => {
          if (!history) return 'Unavailable';
          const finished = (history.runs || []).find(run => runOutcome(run) !== 'running');
          return finished ? words(outcomeLabel(runOutcome(finished))) : history.runs?.length ? 'Running' : 'No runs';
        })()}</span>
      </div>
    </div>
    <div className="topbar-actions">
      {editingOperator ? <form onSubmit={event => { event.preventDefault(); setStoredOperator(tempOperator); setOperator(getStoredOperator()); setEditingOperator(false); }}>
        <input aria-label="Operator name" autoFocus value={tempOperator} onChange={event => setTempOperator(event.target.value)} />
        <Button type="submit">Save</Button><Button onClick={() => setEditingOperator(false)}>Cancel</Button>
      </form> : <Button onClick={() => { setTempOperator(operator); setEditingOperator(true); }} title="Edit operator identity"><UserCheck aria-hidden="true" size={14} />Operator: {operator}</Button>}
      <Button onClick={onToggleChat} aria-pressed={chatOpen} data-testid="copilot-toggle" title="AI copilot, suggestions only">
        <MessageSquare aria-hidden="true" size={16} />Copilot
      </Button>
      <Button onClick={onToggleDrawer} aria-pressed={drawerOpen} data-testid="sse-status-indicator"
        title={streamConnected ? 'Event stream connected' : 'Event stream is not connected'}>
        <Radio aria-hidden="true" size={16} /><span>{SYNTHETIC_DEMO ? 'Events: disconnected (synthetic)' : `Events: ${words(sseStatus).toLowerCase()}`}</span>
      </Button>
    </div>
  </header>;
};
