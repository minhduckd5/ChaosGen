// The one place the UI learns which environment a system, run or report belongs to. Screens render the same layout
// for every environment and take only data from here (its name, its kind); backend routes stay per environment.

export type EnvKind = 'kubernetes' | 'host';

export interface Environment { kind: EnvKind; name: string }

export const ENVIRONMENTS: Record<EnvKind, Environment> = {
  kubernetes: { kind: 'kubernetes', name: 'Kubernetes' },
  host: { kind: 'host', name: 'Bare Metal' },
};

/** connect-host:<profile> is a Bare Metal profile; every other saved Connect id runs through Kubernetes (Chaos Mesh). */
export const envOfInfraId = (infraId?: string | null): Environment =>
  ENVIRONMENTS[infraId?.startsWith('connect-host') ? 'host' : 'kubernetes'];

/** A system profile's Connect driver (GET /v1/telemetry/systems); the Boutique lab has no profile and is Kubernetes. */
export const envOfDriver = (driver?: string | null): Environment => ENVIRONMENTS[driver === 'host' ? 'host' : 'kubernetes'];

/** An Analyze report's resource scope: 'host' units or Kubernetes 'pod's. */
export const envOfScope = (scope?: string | null): Environment => ENVIRONMENTS[scope === 'host' ? 'host' : 'kubernetes'];
