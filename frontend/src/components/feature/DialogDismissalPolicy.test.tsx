import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ExplicitDialogDismissal } from './DialogDismissalPolicy';
import { CalendarEventDialog } from './CalendarEventDialog';
import { CompletionTimeDialog } from './CompletionTimeDialog';
import { ActivityRetakeTimeDialog } from './ActivityRetakeTimeDialog';
import { RetakeTimeDialog } from './RetakeTimeDialog';
afterEach(cleanup);

it.each([false, true])('keeps shared calendar dismissal scoped to Studio (%s)', explicit => {
  const close = vi.fn();
  render(<ExplicitDialogDismissal.Provider value={explicit}><CalendarEventDialog title="Meeting" onClose={close}><input aria-label="Draft" defaultValue="Unchanged" /></CalendarEventDialog></ExplicitDialogDismissal.Provider>);
  const dialog = screen.getByRole('dialog');
  fireEvent.keyDown(dialog, { key: 'Escape' });
  fireEvent.click(dialog.parentElement ?? dialog);
  expect(close).toHaveBeenCalledTimes(explicit ? 0 : 2);
  expect(screen.getByRole('textbox')).toHaveValue('Unchanged');
  close.mockClear();
  fireEvent.click(screen.getByRole('button', { name: 'Close event details' }));
  expect(close).toHaveBeenCalledOnce();
});
it.each(['correction', 'activity-retake', 'quiz-retake'])('retains %s values on Escape, with X available', mode => {
  const close = vi.fn();
  const content = mode === 'correction' ? <CompletionTimeDialog reason="" holidayName="" holidays={[]} submitting={false} serverError="" onSubmit={vi.fn()} onClose={close} />
    : mode === 'activity-retake' ? <ActivityRetakeTimeDialog previousSeconds={60} onChoose={vi.fn()} onClose={close} />
      : <RetakeTimeDialog onChoose={vi.fn()} onClose={close} />;
  render(<ExplicitDialogDismissal.Provider value={true}>{content}</ExplicitDialogDismissal.Provider>);
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
  expect(close).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /Close/ }));
  expect(close).toHaveBeenCalledOnce();
});
