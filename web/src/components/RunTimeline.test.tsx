import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { RunTimeline, type RunWindow } from './RunTimeline';

// the shape of Track B (2026-12-04): window 14:54 for 8 min, one pod kill 14:55:48-14:56:18, frontend errors 14:57-14:58
const START = Date.UTC(2026, 11, 4, 14, 54) / 1000;
const trackB = (change: Partial<RunWindow> = {}): RunWindow => ({
  status: 'observed', window: { observation_start: START, observation_minutes: 8, baseline_end: START },
  impact_windows: [{ service: 'frontend', signal: 'error_rate', first_minute_end: START + 240, last_minute_end: START + 300, peak: 0.67 }],
  faults: [{ name: 'b-s1', target: 'default/productcatalogservice', start: START + 108, end: START + 138, closed: true }],
  ...change,
});

describe('RunTimeline', () => {
  it('lays the fault, the user impact and the verdict on one UTC axis', () => {
    render(<RunTimeline effect={trackB()} resilience="recovered" />);
    const figure = screen.getByTestId('run-timeline');
    expect(figure).toHaveAccessibleName(/14:54–15:02 UTC: 1 fault\(s\), 1 user-impact window\(s\), verdict RECOVERED/);
    const fault = within(screen.getByTestId('run-timeline-fault')).getByRole('img');
    expect(fault).toHaveAccessibleName('b-s1 on productcatalogservice: fault 14:55–14:56 (30 s)');
    expect(fault.style.left).toBe('22.5%');
    const impact = within(screen.getByTestId('run-timeline-impact')).getByRole('img');
    expect(impact).toHaveAccessibleName('User impact: frontend error rate 14:57–14:59');
    expect(impact.className).toContain('bg-recovered-solid');  // impact wears the class it led to
    expect(screen.getByTestId('run-timeline-verdict')).toHaveAttribute('data-role', 'recovered');
    expect(within(screen.getByTestId('run-timeline-phases')).getAllByText(/Before|Fault|Recovery window/)).toHaveLength(3);
    expect(screen.getByText('15:01')).toBeInTheDocument();  // the end is the verdict time in the caption
    expect(screen.getByText(/Verdict at 15:02/)).toBeInTheDocument();
  });

  it('draws a Bare Metal recovery tail and says when a fault has no recorded stop', () => {
    render(<RunTimeline resilience="collapsed" effect={trackB({ faults: [
      { name: 'cpu on backend-jvm', target: 'backend-jvm', start: START + 60, end: START + 120, closed: true, recovered: START + 180 },
      { name: 'b-s2', start: START + 200, end: START + 230, closed: false }] })} />);
    const [cpu, open] = screen.getAllByTestId('run-timeline-fault');
    expect(within(cpu).getByRole('img')).toHaveAccessibleName(
      'cpu on backend-jvm: fault 14:55–14:56 (60 s); healthy again 14:57 (60 s after)');
    expect(within(open).getByRole('img')).toHaveAccessibleName(/no stop recorded/);
    expect(within(open).getByText('open')).toBeInTheDocument();
  });

  it('never invents faults or impact: honest empty and pending states', () => {
    const { rerender } = render(<RunTimeline effect={trackB({ faults: undefined, impact_windows: [] })} resilience="resilient" />);
    expect(screen.queryByTestId('run-timeline-fault')).toBeNull();
    expect(screen.queryByTestId('run-timeline-phases')).toBeNull();
    expect(screen.getByTestId('run-timeline-no-faults')).toBeInTheDocument();
    expect(screen.getByText('None seen in this window')).toBeInTheDocument();
    rerender(<RunTimeline effect={trackB({ status: 'pending' })} resilience={null} />);
    expect(within(screen.getByTestId('run-timeline-impact')).queryByRole('img')).toBeNull();
    expect(screen.getByText('Waiting for Analyze over this window')).toBeInTheDocument();
    expect(screen.getByTestId('run-timeline-verdict')).toHaveAttribute('data-role', 'neutral');
  });
});
