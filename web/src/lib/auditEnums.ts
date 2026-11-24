/**
 * Stage 3 — PathUsed / EventType locked to chaosgen/storage/audit.py.
 * Re-verify with rg at evidence time (Claude line-drift gate).
 */

export const PATH_USED_VALUES = [
  'ai_hitl',
  'api_hitl',
  'api_halt',
  'api_config',
  'operator_direct',
  'skip_gatekeeper',
  'cli_approve_all_force',
  'module_direct',
] as const;

export type PathUsedValue = (typeof PATH_USED_VALUES)[number];

export const EVENT_TYPE_VALUES = [
  'queued',
  'script_approved',
  'approved',
  'rejected',
  'inject_started',
  'inject_finished',
  'rollback',
  'hatch_used',
  'orphan_sweep',
  // MODIFIED: MS-LLM-SOT
  'llm_resolve',
  // MODIFIED: MS-SSH Phase A
  'ssh_host_action',
  'halt',
  'verdict',
  'batch_verdict',
  'model_selection',
] as const;

export type AuditEventTypeValue = (typeof EVENT_TYPE_VALUES)[number];

/** UI filter groups — every PathUsed member appears in exactly one group. */
export const PATH_USED_FILTER_GROUPS: {
  id: string;
  label: string;
  values: readonly PathUsedValue[];
}[] = [
  { id: 'all', label: 'All paths', values: PATH_USED_VALUES },
  { id: 'hitl', label: 'HITL Approval', values: ['ai_hitl', 'api_hitl'] },
  { id: 'direct', label: 'Direct Execution', values: ['operator_direct', 'module_direct'] },
  { id: 'halt', label: 'Emergency HALT', values: ['api_halt'] },
  { id: 'config', label: 'Config / Settings', values: ['api_config'] },
  { id: 'cli_force', label: 'CLI force-approve', values: ['cli_approve_all_force'] },
  { id: 'skip_gk', label: 'Skip gatekeeper', values: ['skip_gatekeeper'] },
];

export function pathUsedInGroup(pathUsed: string, groupId: string): boolean {
  if (groupId === 'all') return true;
  const group = PATH_USED_FILTER_GROUPS.find((g) => g.id === groupId);
  if (!group) return false;
  return (group.values as readonly string[]).includes(pathUsed);
}
