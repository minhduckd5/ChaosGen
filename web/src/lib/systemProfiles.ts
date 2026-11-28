// Bare Metal and Kubernetes Connect profiles with analysis turned on, as checked by GET /v1/telemetry/systems.
// They are edited in Settings > Connect > Bare Metal; Analyze lists the ready ones.
export interface SystemProfile {
  id: string;
  name?: string;
  driver?: 'host' | 'kubernetes';
  identity?: 'host' | 'kubernetes_pod';
  status: 'ready' | 'incomplete';
  problem?: string;
  architecture?: string;
  site?: string;
  calibration?: 'provisional' | 'calibrated';
  units?: string[];
  entry_points?: string[];
  access_logs?: string[];
  baseline_hours?: number;
  retention_seconds?: number;
  blind_spots?: string[];
}

export interface SystemProfilesResponse {
  default: string;
  systems: SystemProfile[];
}

export interface SystemTestResult {
  ok: boolean;
  targets: { kind: 'unit' | 'entry_point' | 'access_log'; name: string; status: 'up' | 'down' | 'not_found' }[];
}

export interface TunnelStatus {
  profile_id: string;
  name?: string;
  state: 'idle' | 'connecting' | 'up' | 'failed';
  error?: string | null;
  local_port?: number | null;
  ports?: number[];
  opened_at?: number | null;
  last_used?: number | null;
  in_use?: number;
  closes_in_seconds?: number | null;
  idle_minutes?: number;
}

export const BOUTIQUE_SYSTEM = 'boutique-lab';

export const readySystems = (data?: SystemProfilesResponse) =>
  (data?.systems || []).filter(system => system.status === 'ready');
