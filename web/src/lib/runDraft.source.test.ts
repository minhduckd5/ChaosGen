import { beforeEach, expect, it } from 'vitest';
import { appendDraft, emptyDraft, loadDraft, newStep, saveDraft } from './runDraft';

const entry = (name: string) => ({ ...emptyDraft(), name, pristine: false, source: name,
  stages: [{ id: 1, steps: [newStep({ target: 'cartservice' })] }] });

beforeEach(() => sessionStorage.clear());

it('an untouched draft filled from one Catalog entry keeps its name as the source', () => {
  saveDraft(emptyDraft());
  appendDraft(entry('cart-latency'));
  expect(loadDraft().source).toBe('cart-latency');
});

it('a second entry added after the first makes a mix that no longer comes from one entry', () => {
  saveDraft(emptyDraft());
  appendDraft(entry('cart-latency'));
  appendDraft(entry('frontend-kill'));
  expect(loadDraft().source).toBeUndefined();
  expect(loadDraft().stages).toHaveLength(2);
});
