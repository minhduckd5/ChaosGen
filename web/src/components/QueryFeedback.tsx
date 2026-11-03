import type { UseQueryResult } from '@tanstack/react-query';

type Props = {
  label: string;
  query: Pick<UseQueryResult, 'data' | 'error' | 'isPending' | 'isError' | 'isFetching' | 'refetch'>;
};

export function QueryFeedback({ label, query }: Props) {
  if (!query.isPending && !query.isError) return null;
  return (
    <div role={query.isError ? 'alert' : 'status'} className="rounded border border-industrial-700 bg-industrial-900 p-3 text-xs text-zinc-300">
      {label}: {query.isPending ? 'Loading…' : query.data !== undefined ? 'Showing stale data — refresh failed.' : 'Failed to load; data is unavailable.'}
      {query.isError && <>
        <span className="ml-2">{query.error?.message}</span>
        <button type="button" disabled={query.isFetching} onClick={() => void query.refetch()}
          className="ml-3 rounded border border-industrial-600 px-2 py-1 disabled:opacity-50">Retry {label}</button>
      </>}
    </div>
  );
}
