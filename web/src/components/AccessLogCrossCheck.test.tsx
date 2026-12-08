import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { crossCheckText } from './EvidenceResults';
import { ProfileTelemetryForm } from './ProfileTelemetryForm';
import type { LogCrossCheck } from '../lib/analyzeEvidence';

vi.mock('../lib/api', () => ({ api: { testSystemProfile: vi.fn() } }));

const base: LogCrossCheck = {
  access_log: 'gateway-log', entry_point: 'petclinic-http', status: 'agree', log_requests_per_second: 4,
  metric_requests_per_second: 4.1, error_rate_minutes_only_in_logs: 0, client_error_rate_minutes_only_in_logs: 0,
};

describe('access-log cross-check', () => {
  it('says when the gateway saw errors the metrics did not', () => {
    expect(crossCheckText({ ...base, error_rate_minutes_only_in_logs: 5 }))
      .toBe('Requests agree vs petclinic-http: 4.00/s in logs, 4.10/s in metrics. 5 min of 5xx seen only in the logs.');
  });

  it('points at a possibly down app when its metrics are missing', () => {
    expect(crossCheckText({ ...base, status: 'metrics_missing', metric_requests_per_second: null }))
      .toContain('petclinic-http had no metrics. The app may have been down.');
  });

  it('adds an access log row paired with the first entry point', async () => {
    const onChange = vi.fn();
    render(<QueryClientProvider client={new QueryClient()}>
      <ProfileTelemetryForm profileId="p1" driver="kubernetes" onChange={onChange}
        value={{ enabled: true, entry_points: [{ name: 'petclinic-http', job: 'app', instance: '', namespace: 'lab-monolith', exclude_uri: '' }] }} />
    </QueryClientProvider>);
    await userEvent.click(screen.getByTestId('host-access-log-add-p1'));
    expect(onChange).toHaveBeenCalledWith(expect.objectContaining({
      access_logs: [expect.objectContaining({ status_field: 'status', entry_point: 'petclinic-http' })],
    }));
  });
});
