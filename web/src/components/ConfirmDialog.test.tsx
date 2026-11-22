import { expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ConfirmDialog } from './ConfirmDialog';

it('stays armed when the parent re-renders on a status poll, and resets when reopened', async () => {
  const dialog = (open: boolean) => <ConfirmDialog open={open} mode="danger" title="Emergency HALT" description="d"
    confirmLabel="EXECUTE HALT" requireArm armLabel="I understand"
    scopeOptions={[{ value: 'global', label: 'All' }]} defaultScope="global" onConfirm={vi.fn()} onCancel={() => {}} />;
  const view = render(dialog(true));
  await userEvent.click(screen.getByLabelText('I understand'));
  view.rerender(dialog(true));
  expect(screen.getByRole('button', { name: 'EXECUTE HALT' })).toBeEnabled();
  view.rerender(dialog(false));
  view.rerender(dialog(true));
  expect(screen.getByRole('button', { name: 'EXECUTE HALT' })).toBeDisabled();
});
