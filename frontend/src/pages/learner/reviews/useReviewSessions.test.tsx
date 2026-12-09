import { cleanup, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { LearnerCalendarEvent } from '@/api/learnerCalendar';
import CoachingHome from '../monthly-coaching/CoachingHome';
import { isReviewSession, useReviewSessions } from './useReviewSessions';

const api = vi.hoisted(() => ({
  calendar: vi.fn(), detail: vi.fn(), reviews: vi.fn(),
  learner: { kind: 'apprenticeship' as 'apprenticeship' | 'commercial', id: '42' },
}));
vi.mock('@/api/learnerCalendar', () => ({ fetchLearnerCalendarEvents: api.calendar }));
vi.mock('@/api/learnerDetail', () => ({ fetchLearnerDetail: api.detail }));
vi.mock('@/api/reviewSessions', () => ({ fetchLearnerReviewSessions: api.reviews }));
vi.mock('@/hooks/useMyLearner', () => ({ useLinkedLearner: () => api.learner }));
vi.mock('@/hooks/useRefreshOnReturn', () => ({ useLiveRefresh: vi.fn() }));

function meeting(sequence: number, overrides: Partial<LearnerCalendarEvent> = {}): LearnerCalendarEvent {
  const date = `2027-${String(sequence).padStart(2, '0')}-15`;
  return {
    id: `imported-review:${sequence}`, eventKey: `imported-review:${sequence}`,
    title: 'Monthly Coaching Meeting', source: 'mcr', type: 'coaching',
    reviewSource: 'aptem', importedReviewType: 'Monthly Coaching Meeting',
    sequence, occurrenceNumber: sequence, status: 'not-scheduled',
    date, targetDate: date, scheduledDate: null, scheduledTime: null,
    durationMinutes: 60, coachName: 'Test Coach', coachEmail: 'coach@example.test',
    meetingProvider: '', meetingLink: '', notes: '', ...overrides,
  };
}

function Home() {
  const { sessions, loading, error, myLearner } = useReviewSessions('mcr');
  return <CoachingHome sessions={sessions} attendance={[]} learner={myLearner}
    today="2026-11-30" loading={loading} error={error} canAct={false} busy={false}
    onSchedule={vi.fn()} onAttend={vi.fn()} onReport={vi.fn()} />;
}

beforeEach(() => {
  vi.clearAllMocks();
  api.learner.kind = 'apprenticeship';
  api.detail.mockResolvedValue(null);
  api.calendar.mockResolvedValue({ events: [] });
  api.reviews.mockResolvedValue({ events: [] });
});
afterEach(cleanup);

describe('monthly coaching programme sessions', () => {
  it.each(['apprenticeship', 'commercial'] as const)(
    'shows eight programme meetings and the completed MCM 1 for a %s learner', async kind => {
      api.learner.kind = kind;
      const completed = meeting(1, { status: 'completed', date: '2026-10-27', targetDate: '2026-10-27' });
      const legacyBooking = meeting(1, {
        id: 'legacy-booking', eventKey: 'mcr:legacy:1', importedReviewType: undefined,
        bookingOnly: true, reviewSource: 'unlinked-booking', status: 'scheduled',
        date: completed.date, targetDate: completed.targetDate, scheduledDate: completed.date,
        scheduledTime: '10:00', reviewAttendance: 'pending',
      });
      const events = [legacyBooking, completed, ...Array.from({ length: 7 }, (_, index) => meeting(index + 2))];
      api.calendar.mockResolvedValue({ events });
      render(<MemoryRouter><Home /></MemoryRouter>);

      const timeline = await screen.findByRole('region', { name: 'Monthly coaching programme timeline' });
      expect(within(timeline).getByText('8 meetings')).toBeVisible();
      expect(within(timeline).getAllByRole('button', { name: /^.+, .+, (Attended|Planned)$/ })).toHaveLength(8);
      expect(within(timeline).getByRole('button', { name: /27 Oct 2026, Attended$/ })).toHaveTextContent('MCM 1');
      expect(within(timeline).getAllByText('MCM 1', { exact: true })).toHaveLength(1);
      expect(within(timeline).queryByRole('button', { name: /Awaiting attendance$/ })).not.toBeInTheDocument();
      // Calendar appointments and attendance evidence remain in the original response.
      expect(events).toHaveLength(9);
      expect(events[0]).toBe(legacyBooking);
    },
  );

  it('retains distinct programme meetings on the same day and their durable identities', async () => {
    const events = [meeting(1), meeting(2, { date: '2027-01-15', targetDate: '2027-01-15' })];
    api.calendar.mockResolvedValue({ events });
    const { result } = renderHook(() => useReviewSessions('mcr'));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.sessions).toEqual(events);
  });

  it('shows an imported Aptem MCM target and appointment separately without an LMS booking', async () => {
    const row = meeting(2, {
      status: 'scheduled', date: '2027-01-12', targetDate: '2026-11-25',
      scheduledDate: '2027-01-12', scheduledTime: '14:00',
      importedReview: {
        id: '2', aptemReviewId: 'source-2', name: 'Monthly Coaching Meeting 2',
        type: 'Monthly Coaching Meeting', reviewerName: 'Synthetic Coach',
        targetDate: '2026-11-25', plannedDate: '2027-01-12', plannedTime: '14:00',
        aptemDateVerified: true,
        completedDate: null, status: 'scheduled', extractionStatus: 'partial',
        detailsAvailable: false, sections: [],
      },
    });
    api.calendar.mockResolvedValue({ events: [row] });
    render(<MemoryRouter><Home /></MemoryRouter>);

    const card = within(await screen.findByRole('article', { name: 'Current coaching meeting' }));
    const timeline = within(screen.getByRole('region', { name: 'Monthly coaching programme timeline' }));
    expect(timeline.getByText('12 Jan 2027')).toBeVisible();
    expect(timeline.queryByText('25 Nov 2026')).not.toBeInTheDocument();
    expect(card.getByText('Original target date')).toBeVisible();
    expect(card.getByText(/25 Nov 2026/)).toBeVisible();
    expect(card.getByText('Scheduled in Aptem')).toBeVisible();
    expect(card.getByText(/12 Jan 2027/)).toBeVisible();
    expect(card.getByText('14:00 · Europe/London')).toBeVisible();
    expect(card.getByText('LMS booked meeting')).toBeVisible();
    expect(card.getByText('No LMS booking recorded')).toBeVisible();
  });

  it('keeps the native MCM date labels and booking display', async () => {
    api.calendar.mockResolvedValue({ events: [meeting(2, {
      reviewSource: 'curriculum', importedReviewType: undefined,
      status: 'scheduled', targetDate: '2026-12-15', date: '2027-01-12',
      scheduledDate: '2027-01-12', scheduledTime: '14:00',
    })] });
    render(<MemoryRouter><Home /></MemoryRouter>);

    const card = within(await screen.findByRole('article', { name: 'Current coaching meeting' }));
    expect(card.getByText('Planned date')).toBeVisible();
    expect(card.getByText('Booked meeting')).toBeVisible();
    expect(card.queryByText('Original target date')).not.toBeInTheDocument();
    expect(card.queryByText('Scheduled in Aptem')).not.toBeInTheDocument();
  });

  it('does not show an unverified Aptem MCM date as a booked appointment', async () => {
    api.calendar.mockResolvedValue({ events: [meeting(2, {
      status: 'scheduled', date: '2027-01-15', targetDate: '2027-01-15',
      scheduledDate: null, scheduledTime: null,
      importedReview: {
        id: '2', aptemReviewId: 'source-2', name: 'Monthly Coaching Meeting 2',
        type: 'Monthly Coaching Meeting', reviewerName: 'Synthetic Coach',
        targetDate: null, plannedDate: '2027-01-15', plannedTime: '09:00',
        aptemDateVerified: false, completedDate: null, status: 'scheduled',
        extractionStatus: 'partial', detailsAvailable: false, sections: [],
      },
    })] });
    render(<MemoryRouter><Home /></MemoryRouter>);

    const card = within(await screen.findByRole('article', { name: 'Current coaching meeting' }));
    expect(card.getByText('Original target date')).toBeVisible();
    expect(card.getByText('Not recorded')).toBeVisible();
    expect(card.getByText('Scheduled in Aptem')).toBeVisible();
    expect(card.getByText('Date not verified')).toBeVisible();
    expect(card.queryByText('09:00 · Europe/London')).not.toBeInTheDocument();
  });

  it('retains native and migrated MCM forms but excludes standalone bookings', () => {
    const native = meeting(1, {
      reviewSource: 'curriculum', importedReviewType: undefined,
      reviewTemplateId: 'template-1', reviewTypeCode: 'mcm',
    });
    expect(isReviewSession(native, 'mcr')).toBe(true);
    expect(isReviewSession(meeting(1, { migratedForm: true }), 'mcr')).toBe(true);
    expect(isReviewSession({ ...native, bookingOnly: true }, 'mcr')).toBe(false);
    expect(isReviewSession(meeting(1, { bookingOnly: true }), 'mcr')).toBe(false);
  });

  it('preserves progress-review and ordinary-review classification', () => {
    expect(isReviewSession(meeting(1, { source: 'progress-review', importedReviewType: 'Progress Review' }), 'progress-review')).toBe(true);
    expect(isReviewSession(meeting(1, {
      source: 'review', importedReviewType: undefined, reviewTemplateId: 'ordinary-template',
    }), 'review')).toBe(true);
    expect(isReviewSession(meeting(1), 'progress-review')).toBe(false);
    expect(isReviewSession(meeting(1), 'review')).toBe(false);
  });
});
