// One source for what waits on the operator and what runs, across every environment: the Kubernetes pending list,
// the Bare Metal host-fault queue and generated proposals. Every count and list reads from here.
import { useQuery } from '@tanstack/react-query';
import { api } from './api';
import { inStage } from './queueStage';
import { matchesInfraFilter, type InfraTargetContext } from './connectedEnvironments';
import { proposalInfraId, type HostFaultRow, type HostProposal } from './hostFaults';
import type { PendingExperiment } from '../types';

export const hostInfraId = (profileId: string) => `connect-host:${profileId}`;

export interface QueueState {
  loaded: boolean;
  pending: PendingExperiment[];
  host: HostFaultRow[];
  proposals: HostProposal[];
  /** waiting: everything that needs the operator (approvals and queued runs); running: host runs in progress. */
  counts: { approval: number; queued: number; running: number; waiting: number };
}

type Filter = Pick<InfraTargetContext, 'id' | 'isLegacySingleton' | 'bareInfraId'>;

export function queueState(pending: PendingExperiment[] | undefined, host: HostFaultRow[] | undefined,
  proposals: HostProposal[], filter?: Filter): QueueState {
  const keep = (infraId?: string | null) => !filter || matchesInfraFilter(infraId, filter);
  const k8s = (pending ?? []).filter(row => keep(row.infra_id));
  const hostRows = (host ?? []).filter(row => keep(hostInfraId(row.profile_id)));
  const props = proposals.filter(row => keep(proposalInfraId(row)));
  return {
    loaded: pending !== undefined, pending: k8s, host: hostRows, proposals: props,
    counts: {
      approval: inStage(k8s, 'approval').length + props.length,
      queued: inStage(k8s, 'queued').length + hostRows.filter(row => row.state === 'queued').length,
      running: hostRows.filter(row => row.state === 'running').length,
      waiting: k8s.length + hostRows.filter(row => row.state === 'queued').length + props.length,
    },
  };
}

/** The Bare Metal run in progress, if any. Host runs live outside the Kubernetes orchestrator, so its state stays idle. */
export function runningHost(state: QueueState): HostFaultRow | undefined {
  return state.host.find(row => row.state === 'running');
}

/** A reader's name for a host run: the scenario name, or "cpu on backend-jvm" for a single fault. */
export function hostRunName(row: HostFaultRow): string {
  return row.plan.name ?? `${row.plan.fault} on ${row.plan.unit}`;
}

export function useQueueState(filter?: Filter): QueueState {
  const pending = useQuery({ queryKey: ['pending'], queryFn: api.getPending, refetchInterval: 3000 });
  const host = useQuery({ queryKey: ['host-faults'], queryFn: () => api.listHostFaults(), retry: false,
    refetchInterval: query => (query.state.data?.running.length ? 2000 : 5000) });
  const proposals = useQuery({ queryKey: ['host-proposals'], queryFn: () => api.listHostProposals(), retry: false,
    refetchInterval: 5000 });
  return queueState(pending.data?.pending, host.data?.items, proposals.data?.items ?? [], filter);
}
