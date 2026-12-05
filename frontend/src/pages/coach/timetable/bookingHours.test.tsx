import type { ReactNode } from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import CoachTimetablePage from './page';

const mocks = vi.hoisted(() => ({ fetch: vi.fn(), book: vi.fn() }));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => ({ email: 'coach@example.invalid', name: 'Example Coach', isInitialized: true, isViewingAsCoach: false }) }));
vi.mock('@/lib/coachFetch', () => ({ coachFetch: mocks.fetch }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <>{children}</> }));
vi.mock('@/pages/coach/shared/calendarEvents', async original => ({
  ...await original<typeof import('@/pages/coach/shared/calendarEvents')>(),
  bookCoachCalendarEvent: mocks.book,
}));

const event = {
  id: 'catch-up-example', eventKey: 'catch-up-example', title: 'Catch-up', source: 'catch-up',
  type: 'coaching', status: 'not-scheduled', priority: 'normal', learnerId: '7',
  learner: 'Example Learner', email: 'learner@example.invalid', programme: 'Example Programme',
  year: 2099, month: 0, dayOfMonth: 5, dayOfWeek: 1, startHour: 9, endHour: 10,
  targetDate: '2099-01-05', schedulerOnly: true,
};

beforeEach(() => {
  vi.stubGlobal('AppIcon', () => null);
  vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Unexpected network request'); }));
  mocks.fetch.mockResolvedValue(new Response(JSON.stringify({ events: [], schedulerQueues: { catchUp: [event] } })));
  mocks.book.mockResolvedValue({ event: { ...event, status: 'scheduled', scheduledTime: '09:00' } });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.unstubAllGlobals(); });

it.each(['catch-up', 'student-support'])('prevents %s booking before 09:00 and submits 09:00', async source => {
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  const create = screen.getByRole('button', { name: /Create session/i });
  await waitFor(() => expect(create).toBeEnabled());
  fireEvent.click(create);
  if (source === 'student-support') fireEvent.click(screen.getByRole('button', { name: /Support Extra support/i }));
  const input = screen.getByLabelText(/^Time/);
  const submit = screen.getByRole('button', { name: 'Book Session' });
  fireEvent.change(input, { target: { value: '08:59' } });
  expect(input).toBeInvalid();
  expect(submit).toBeDisabled();
  fireEvent.click(submit);
  expect(mocks.book).not.toHaveBeenCalled();
  fireEvent.change(input, { target: { value: '09:00' } });
  expect(input).toBeValid();
  expect(submit).toBeEnabled();
  fireEvent.click(submit);
  await waitFor(() => expect(mocks.book).toHaveBeenCalledWith(expect.objectContaining({ sessionType: source, scheduledTime: '09:00' })));
});

it('explains and blocks a Support start outside 15-minute intervals', async () => {
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: /Create session/i }));
  fireEvent.click(screen.getByRole('button', { name: /Support Extra support/i }));
  const input = screen.getByLabelText(/^Time/);
  const submit = screen.getByRole('button', { name: 'Book Session' });
  fireEvent.change(input, { target: { value: '09:07' } });
  expect(input).toBeInvalid();
  expect(submit).toBeDisabled();
  expect(screen.getByText(/15-minute intervals/)).toBeInTheDocument();
  expect(mocks.book).not.toHaveBeenCalled();
});

it.each([
  'The coach is busy at that time. Please choose another time.',
  "Could not verify the coach's Outlook calendar. No changes were saved. Please retry.",
])('shows the Support booking reason: %s', async message => {
  mocks.book.mockRejectedValueOnce(new Error(message));
  render(<MemoryRouter><CoachTimetablePage /></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: /Create session/i }));
  fireEvent.click(screen.getByRole('button', { name: /Support Extra support/i }));
  fireEvent.change(screen.getByLabelText(/^Time/), { target: { value: '09:00' } });
  const submit = screen.getByRole('button', { name: 'Book Session' });
  await waitFor(() => expect(submit).toBeEnabled());
  fireEvent.click(submit);
  expect(await screen.findByText(message)).toBeInTheDocument();
});
