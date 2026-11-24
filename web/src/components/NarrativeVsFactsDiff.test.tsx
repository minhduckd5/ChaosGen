import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { NarrativeVsFactsDiff } from './NarrativeVsFactsDiff';

/**
 * Gate 3 (Stage 3) — unpaired honesty is mandatory evidence.
 * When telemetryFacts is null, UI must show the empty-state string and must
 * not invent latency / error-rate / duration metric fields.
 */
describe('NarrativeVsFactsDiff unpaired honesty', () => {
  it('renders empty state and no fabricated metric fields when telemetryFacts is null', () => {
    render(
      <NarrativeVsFactsDiff
        joinKey="run_id"
        runId="run-unpaired-fixture"
        hypothesis={{
          rationale: 'Hypothesis only — no paired facts',
          experiment_name: 'fixture-experiment',
        }}
        telemetryFacts={null}
      />
    );

    expect(
      screen.getByText('No matching telemetry / verdict')
    ).toBeInTheDocument();
    expect(screen.getByText(/Numbers are not fabricated/i)).toBeInTheDocument();

    // Metric field labels must NOT appear when unpaired (no fabrication path)
    expect(screen.queryByText('P99 Latency:')).not.toBeInTheDocument();
    expect(screen.queryByText('Error Rate:')).not.toBeInTheDocument();
    expect(screen.queryByText('Actual Duration:')).not.toBeInTheDocument();
    expect(screen.queryByText('Steady State Restored:')).not.toBeInTheDocument();
    expect(screen.queryByText('Verdict / SLI:')).not.toBeInTheDocument();
  });

  it('renders metric fields only when a paired telemetryFacts object is provided', () => {
    render(
      <NarrativeVsFactsDiff
        joinKey="run_id"
        runId="run-paired-fixture"
        hypothesis={{ rationale: 'Paired case' }}
        telemetryFacts={{
          verdict: 'PASS',
          measured_latency_p99: '42ms',
          error_rate_percentage: '0.1%',
          duration_actual: '12s',
          steady_state_recovered: true,
          source: 'test-fixture',
        }}
      />
    );

    expect(
      screen.queryByText('No matching telemetry / verdict')
    ).not.toBeInTheDocument();
    expect(screen.getByText('P99 Latency:')).toBeInTheDocument();
    expect(screen.getByText('42ms')).toBeInTheDocument();
    expect(screen.getByText('Error Rate:')).toBeInTheDocument();
    expect(screen.getByText('0.1%')).toBeInTheDocument();
  });
});
