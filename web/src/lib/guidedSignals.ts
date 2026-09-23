/** Guided Discovery / golden-signal types (legacy GUI parity). */

export type SignalBucket = 'traffic' | 'errors' | 'latency' | 'saturation' | 'logs';

export type DiscoveredSignal = {
  id: string;
  bucket: SignalBucket;
  metric: string;
  query: string;
  source: 'prometheus' | 'loki';
  suggested: boolean;
  service_label: string;
  display_name?: string;
};

export type GuidedCatalogResponse = {
  ok: boolean;
  namespace: string;
  queries: DiscoveredSignal[];
  service_label: string;
  prom_services: string[];
  loki_apps: string[];
  warnings: string[];
  stack_summary: string;
  suggested_count: number;
  query_count: number;
};

export const BUCKET_ORDER: SignalBucket[] = [
  'traffic',
  'errors',
  'latency',
  'saturation',
  'logs',
];

export const BUCKET_LABELS: Record<SignalBucket, string> = {
  traffic: 'Traffic',
  errors: 'Errors',
  latency: 'Latency',
  saturation: 'Saturation',
  logs: 'Logs',
};

export function previewQuery(query: string, max = 72): string {
  if (query.length <= max) return query;
  return `${query.slice(0, max - 1)}…`;
}
