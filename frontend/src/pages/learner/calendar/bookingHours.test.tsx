import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LearnerCalendarContent } from './page';

const mocks = vi.hoisted(() => ({ events: vi.fn(), slots: vi.fn(), book: vi.fn() }));
vi.mock('@/hooks/useMyLearner', () => ({ useLinkedLearner: () => ({ kind: 'commercial', id: '7' }) }));
vi.mock('@/hooks/useRefreshOnReturn', () => ({ useLiveRefresh: () => undefined }));
vi.mock('../reviews/useImportedMeetingBooking', () => ({ useImportedMeetingBooking: () => ({ target: null, error: '' }) }));
vi.mock('../reviews/LearnerReviewInstanceForm.helpers', () => ({ useLearnerReviewInstance: () => ({}) }));
vi.mock('@/api/learnerCalendar', async original => ({
  ...await original<typeof import('@/api/learnerCalendar')>(),
  fetchLearnerCalendarEvents: async () => ({ events: mocks.events(), bookingCalendar: { today: '2099-01-05', coveredYears: [2099], bankHolidays: [] } }),
  fetchLearnerCoach: async () => ({ coachEmail: 'coach@example.invalid', coachName: 'Example Coach' }),
  fetchCalendarConnections: async () => ({ connections: [] }),
  fetchCoachSessionSlots: mocks.slots,
  fetchReviewSlots: mocks.slots,
  bookLearnerCalendarSession: mocks.book,
}));

beforeEach(() => {
  vi.stubGlobal('AppIcon', () => null);
  vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Unexpected network request'); }));
  mocks.events.mockReturnValue([]);
  mocks.slots.mockResolvedValue(['08:00', '08:45', '09:00', '09:30', '12:00']);
  mocks.book.mockResolvedValue({ event: { eventKey: 'example', source: 'student-support', status: 'scheduled' } });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.unstubAllGlobals(); });

it.each(['catch-up', 'student-support'])('the learner %s picker excludes early slots and submits 09:00', async sessionType => {
  render(<MemoryRouter><LearnerCalendarContent /></MemoryRouter>);
  await screen.findByRole('button', { name: 'Book Coach Session' });
  await waitFor(() => expect(screen.queryByText(/Could not load your coaching sessions/)).not.toBeInTheDocument());
  fireEvent.click(screen.getByRole('button', { name: 'Book Coach Session' }));
  if (sessionType === 'student-support') fireEvent.click(screen.getByRole('button', { name: /Student Support/ }));
  const picker = screen.getByRole('combobox', { name: 'Time (UK time, Europe/London)' });
  await waitFor(() => expect(within(picker).getByRole('option', { name: '09:00' })).toBeInTheDocument());
  expect(within(picker).queryByRole('option', { name: '08:00' })).not.toBeInTheDocument();
  expect(within(picker).queryByRole('option', { name: '08:45' })).not.toBeInTheDocument();
  expect(within(picker).getByRole('option', { name: '09:30' })).toBeInTheDocument();
  fireEvent.change(picker, { target: { value: '09:00' } });
  fireEvent.click(screen.getByRole('button', { name: 'Book Session' }));
  await waitFor(() => expect(mocks.book).toHaveBeenCalledWith('commercial', '7', expect.objectContaining({ sessionType, scheduledTime: '09:00' })));
});

it('uses the original Aptem review type in the PR session picker', async () => {
  const imported = (id: string, title: string, type: string, source = 'progress-review') => ({
    id, title, source, date: '2099-02-02', status: 'not-scheduled', reviewSource: 'aptem',
    sequence: 6,
    reviewTypeCode: source === 'mcr' ? 'mcm' : 'progress_review',
    importedReview: { id, type, name: title },
  });
  mocks.events.mockReturnValue([
    imported('pr', 'Progress Review 5', 'Progress Review'),
    imported('radar', 'Progress Review + Skills Radar 4', 'Progress Review (+ Skills Radar)'),
    imported('gateway', 'Gateway Review', 'Gateway Review'),
    imported('support', 'Personal Support Plan', 'Personal Support Plan'),
    imported('mcm', 'Monthly Coaching Meeting', 'Monthly Coaching Meeting', 'mcr'),
    { id: 'native-pr', title: 'Native progress review', sequence: 2, source: 'progress-review', date: '2099-02-03', status: 'not-scheduled' },
  ]);

  render(<MemoryRouter><LearnerCalendarContent renderMeetingActions={() => <p>Studio coaching action</p>} /></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: 'Book Coach Session' }));
  fireEvent.click(screen.getByRole('button', { name: /^PR\b/ }));
  const sessions = within(screen.getByRole('region', { name: 'Existing programme sessions' }));
  expect(await sessions.findByText('Progress Review 5')).toBeVisible();
  expect(sessions.getByText('Progress Review + Skills Radar 4')).toBeVisible();
  expect(sessions.getByText('Native progress review #2')).toBeVisible();
  expect(sessions.queryByRole('button', { name: /Gateway Review/ })).not.toBeInTheDocument();
  expect(sessions.queryByRole('button', { name: /Personal Support Plan/ })).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /^MCM\b/ }));
  expect(sessions.getByText('Monthly Coaching Meeting #6')).toBeVisible();
  expect(sessions.getAllByRole('button')).toHaveLength(1);

  const types = within(screen.getByRole('group', { name: 'Session Type' }));
  fireEvent.click(types.getByRole('button', { name: /^Gateway\b/ }));
  expect(sessions.getByText('Gateway Review')).toBeVisible();
  expect(sessions.getAllByRole('button')).toHaveLength(1);
  fireEvent.click(sessions.getByRole('button', { name: /Gateway Review/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Schedule Gateway Review' }));
  const submit = await screen.findByRole('button', { name: 'Book Session' });
  await waitFor(() => expect(submit).toBeEnabled());
  fireEvent.click(submit);
  await waitFor(() => expect(mocks.book).toHaveBeenCalledWith('commercial', '7', expect.objectContaining({
    sessionType: 'progress-review', reviewId: 'gateway',
  })));
});

it.each([
  { label: 'PR', source: 'progress-review', type: 'Progress Review' },
  { label: 'MCM', source: 'mcr', type: 'Monthly Coaching Meeting' },
])('orders $label by target date and occurrence while showing the appointment date', async ({ label, source, type }) => {
  const session = (id: string, targetDate: string, scheduledDate: string, sequence: number, occurrenceNumber: number | null = null) => ({
    id, title: id, source, sequence, occurrenceNumber, reviewSource: 'aptem', status: 'scheduled',
    targetDate: source === 'mcr' ? targetDate : scheduledDate,
    date: scheduledDate, scheduledDate, scheduledTime: '14:00',
    importedReview: { id, name: id, type, targetDate },
  });
  mocks.events.mockReturnValue([
    session('Later occurrence', '2099-01-25', '2098-12-03', 4, 8),
    session('Earlier occurrence', '2099-01-25', '2099-02-12', 5, 7),
    session('Rescheduled session', '2098-12-01', '2099-03-02', 1),
  ]);

  render(<MemoryRouter><LearnerCalendarContent /></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: 'Book Coach Session' }));
  const picker = within(screen.getByRole('group', { name: 'Session Type' }));
  fireEvent.click(picker.getByRole('button', { name: new RegExp(`^${label}\\b`) }));
  const sessions = within(screen.getByRole('region', { name: 'Existing programme sessions' }));
  const [rescheduled, earlier, later] = await sessions.findAllByRole('button');
  expect(rescheduled).toHaveAccessibleName(/Rescheduled session.*2 Mar 2099.*14:00/);
  expect(earlier).toHaveAccessibleName(/Earlier occurrence/);
  expect(later).toHaveAccessibleName(/Later occurrence/);
});
