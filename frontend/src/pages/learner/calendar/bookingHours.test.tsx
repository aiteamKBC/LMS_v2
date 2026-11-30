import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LearnerCalendarContent } from './page';

const mocks = vi.hoisted(() => ({ slots: vi.fn(), book: vi.fn() }));
vi.mock('@/hooks/useMyLearner', () => ({ useLinkedLearner: () => ({ kind: 'commercial', id: '7' }) }));
vi.mock('@/hooks/useRefreshOnReturn', () => ({ useLiveRefresh: () => undefined }));
vi.mock('../reviews/useImportedMeetingBooking', () => ({ useImportedMeetingBooking: () => ({ target: null, error: '' }) }));
vi.mock('../reviews/LearnerReviewInstanceForm.helpers', () => ({ useLearnerReviewInstance: () => ({}) }));
vi.mock('@/api/learnerCalendar', async original => ({
  ...await original<typeof import('@/api/learnerCalendar')>(),
  fetchLearnerCalendarEvents: async () => ({ events: [], bookingCalendar: { today: '2099-01-05', coveredYears: [2099], bankHolidays: [] } }),
  fetchLearnerCoach: async () => ({ coachEmail: 'coach@example.invalid', coachName: 'Example Coach' }),
  fetchCalendarConnections: async () => ({ connections: [] }),
  fetchCoachSessionSlots: mocks.slots,
  bookLearnerCalendarSession: mocks.book,
}));

beforeEach(() => {
  vi.stubGlobal('AppIcon', () => null);
  vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Unexpected network request'); }));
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
