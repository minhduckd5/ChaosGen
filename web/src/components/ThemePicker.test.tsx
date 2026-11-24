import { describe, expect, it, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ThemePicker } from './ThemePicker';
import { THEME_STORAGE_KEY } from '../theme/theme';

describe('ThemePicker', () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute('data-theme');
  });

  it('applies the selected Claude palette immediately', async () => {
    const user = userEvent.setup();
    render(<ThemePicker />);

    await user.click(screen.getByRole('radio', { name: /claude dark/i }));

    expect(document.documentElement.getAttribute('data-theme')).toBe('claude-dark');
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('claude-dark');
    expect(screen.getByRole('radio', { name: /claude dark/i })).toBeChecked();
  });
});
