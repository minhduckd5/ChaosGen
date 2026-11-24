export const THEME_STORAGE_KEY = 'chaosgen.theme';

export const THEMES = [
  {
    id: 'claude',
    label: 'Claude',
    description: 'Warm paper background with terracotta accent.',
  },
  {
    id: 'claude-dark',
    label: 'Claude Dark',
    description: 'Warm charcoal surfaces with the same terracotta accent.',
  },
  {
    id: 'industrial',
    label: 'Industrial',
    description: 'Existing cold-slate operations console.',
  },
] as const;

export type ThemeId = (typeof THEMES)[number]['id'];

const ALLOWED = new Set<string>(THEMES.map((theme) => theme.id));

export function isThemeId(value: string | null | undefined): value is ThemeId {
  return Boolean(value && ALLOWED.has(value));
}

export function readTheme(): ThemeId {
  try {
    const stored = localStorage.getItem(THEME_STORAGE_KEY);
    return isThemeId(stored) ? stored : 'claude';
  } catch {
    return 'claude';
  }
}

export function applyTheme(theme: ThemeId): void {
  document.documentElement.setAttribute('data-theme', theme);
  document.documentElement.style.colorScheme = theme === 'claude' ? 'light' : 'dark';
  try {
    localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Private mode can reject storage; the DOM attribute still applies for this tab.
  }
}
