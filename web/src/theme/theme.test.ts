import { describe, expect, it, beforeEach } from 'vitest';
import { applyTheme, readTheme, THEME_STORAGE_KEY, THEMES } from './theme';

describe('readTheme', () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute('data-theme');
  });

  it('defaults to the Claude light palette when nothing is stored', () => {
    expect(readTheme()).toBe('claude');
  });

  it('returns a stored allowed theme', () => {
    localStorage.setItem(THEME_STORAGE_KEY, 'industrial');
    expect(readTheme()).toBe('industrial');
  });

  it('rejects unknown stored values and falls back to Claude', () => {
    localStorage.setItem(THEME_STORAGE_KEY, 'matrix');
    expect(readTheme()).toBe('claude');
  });
});

describe('applyTheme', () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.removeAttribute('data-theme');
  });

  it('persists the selection and stamps data-theme on the document', () => {
    applyTheme('claude-dark');
    expect(document.documentElement.getAttribute('data-theme')).toBe('claude-dark');
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('claude-dark');
    expect(readTheme()).toBe('claude-dark');
  });

  it('exposes Industrial and both Claude palettes as settings options', () => {
    expect(THEMES.map((theme) => theme.id)).toEqual(['claude', 'claude-dark', 'industrial']);
  });
});
