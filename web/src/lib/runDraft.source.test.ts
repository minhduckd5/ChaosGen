import { beforeEach, expect, it } from 'vitest';
import { appendDraft, emptyDraft, loadDraft, newStep, pinOf, saveDraft } from './runDraft';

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

it('a Catalog entry added after a proposal\'s stages makes a mix that no longer answers that proposal', () => {
  saveDraft({ ...entry('cart-latency'), source: undefined, proposal: 'a1b2c3d4e5f60718' });
  appendDraft(entry('frontend-kill'));
  expect(loadDraft().proposal).toBeUndefined();
});

it('reads the one profile a batch is pinned to, and none when its steps disagree', () => {
  const step = (pin?: string) => ({ target: { name: 'application' }, faults: [], ...(pin ? { pinned_infra_id: pin } : {}) });
  expect(pinOf({ name: 'b', stages: [{ steps: [step('connect-kubernetes:a'), step('connect-kubernetes:a')] }] })).toBe('connect-kubernetes:a');
  expect(pinOf({ name: 'b', stages: [{ steps: [step('connect-kubernetes:a')] }, { steps: [step('connect-kubernetes:b')] }] })).toBe('');
  expect(pinOf({ name: 'b', stages: [{ steps: [step()] }] })).toBe('');
});
