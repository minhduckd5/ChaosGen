import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { QueryFeedback } from './QueryFeedback';

describe('Query feedback', () => {
  it.each([
    [undefined, true, false, 'Loading…'],
    [undefined, false, true, 'Failed to load; data is unavailable.'],
    [{ count: 0 }, false, true, 'Showing stale data — refresh failed.'],
  ])('distinguishes loading, failed and stale data', (data, isPending, isError, message) => {
    render(<QueryFeedback label="Queue" query={{ data, isPending, isError, isFetching: false,
      error: isError ? new Error('synthetic outage') : null, refetch: vi.fn() }} />);
    expect(screen.getByText(new RegExp(String(message)))).toBeInTheDocument();
    expect(screen.queryByText(/empty|idle/i)).not.toBeInTheDocument();
  });
});
