/// <reference types="node" />
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { THEMES } from './theme';

// read from disk (vitest runs from web/): vitest stubs CSS imports, even ?raw, to empty strings
const css = readFileSync(`${process.cwd()}/src/theme/tokens.css`, 'utf-8');

// WCAG 2.1 AA: 4.5:1 for text, 3:1 for non-text UI parts such as borders.
const TEXT = 4.5;
const UI = 3;
const ROLES = ['survived', 'recovered', 'collapsed', 'running', 'pending', 'neutral'] as const;

function themeVars(theme: string): Record<string, string> {
  const block = [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)]
    .find(([, selector]) => selector.includes(`data-theme='${theme}'`));
  if (!block) throw new Error(`no token block for theme ${theme}`);
  return Object.fromEntries([...block[2].matchAll(/--([\w-]+):\s*([^;]+);/g)].map(([, k, v]) => [k, v.trim()]));
}

function luminance(channels: string): number {
  const [r, g, b] = channels.split(/\s+/).map(Number).map((c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

describe.each(THEMES.map((t) => t.id))('status tokens meet WCAG AA in the %s theme', (theme) => {
  const v = themeVars(theme);
  const card = v['c-industrial-900'];
  const page = v['c-industrial-950'];

  it.each(ROLES)('%s', (role) => {
    const get = (part: string) => {
      const value = v[`s-${role}-${part}`];
      expect(value, `--s-${role}-${part} missing in ${theme}`).toBeTruthy();
      return value;
    };
    const ratios = {
      'fg on muted': contrast(get('fg'), get('bg')),
      'fg on card': contrast(get('fg'), card),
      'fg on page': contrast(get('fg'), page),
      'on on solid': contrast(get('on'), get('solid')),
    };
    for (const [pair, ratio] of Object.entries(ratios)) {
      expect(ratio, `${theme} ${role} ${pair} = ${ratio.toFixed(2)}`).toBeGreaterThanOrEqual(TEXT);
    }
    const border = contrast(get('border'), card);
    expect(border, `${theme} ${role} border on card = ${border.toFixed(2)}`).toBeGreaterThanOrEqual(UI);
  });
});

it.each(THEMES.map((t) => t.id))('primary button text meets AA on the accent in the %s theme', (theme) => {
  const v = themeVars(theme);
  const ratio = contrast(v['c-accent-on'], v['c-cyan-600']);
  expect(ratio, `${theme} accent-on on cyan-600 = ${ratio.toFixed(2)}`).toBeGreaterThanOrEqual(TEXT);
});

it('the contrast helper matches the WCAG reference values', () => {
  expect(contrast('0 0 0', '255 255 255')).toBeCloseTo(21, 5);
  expect(contrast('118 118 118', '255 255 255')).toBeCloseTo(4.54, 2);
});
