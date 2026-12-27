import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import SummaryReport from './SummaryReport';

it('keeps the report date range bounded and updates the day count', async () => {
  const user = userEvent.setup();
  render(<SummaryReport rows={[]} defaultStart="2026-12-14" defaultEnd="2026-12-20" loading={false} getStatus={vi.fn()} scopeLabel="Test" />);

  expect(screen.getByText('7 days')).toBeInTheDocument();
  await user.click(screen.getByRole('combobox', { name: 'From' }));
  const calendar = screen.getByRole('dialog', { name: 'Choose from' });
  expect(within(calendar).getByRole('button', { name: 'Monday, 21 December 2026' })).toBeDisabled();
  await user.click(within(calendar).getByRole('button', { name: 'Tuesday, 15 December 2026' }));
  expect(screen.getByText('6 days')).toBeInTheDocument();

  await user.click(screen.getByRole('combobox', { name: 'To' }));
  expect(within(screen.getByRole('dialog', { name: 'Choose to' })).getByRole('button', { name: 'Monday, 14 December 2026' })).toBeDisabled();
  await user.click(screen.getByRole('button', { name: /Reset to current week/i }));
  expect(screen.getByText('7 days')).toBeInTheDocument();
});
