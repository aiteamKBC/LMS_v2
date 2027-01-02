import type { ReactNode } from 'react';
import { Suspense } from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { Link, matchRoutes, MemoryRouter, Route, Routes, useLocation, type RouteObject } from 'react-router-dom';
import routes from '@/router/config';
import { rememberSignedInLearner } from '@/hooks/useMyLearner';
import { fetchLearnerCalendarEvents, bookLearnerCalendarSession } from '@/api/learnerCalendar';
import { readLearningViewSelection } from '@/features/learning-view/session';
import { cloneCalendarColors, DEFAULT_CALENDAR_COLORS, saveCalendarColors } from '@/pages/coach/timetable/calendarColors';
import { fetchLearnerReviewSessions } from '@/api/reviewSessions';

const session = vi.hoisted(() => ({ account: {
  id: 42, role: 'learner' as 'learner' | 'staff', subjectId: 125 as number | null,
  learnerType: 'commercial' as 'commercial' | 'apprenticeship', displayName: 'Calendar Learner',
} }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: session.account }, logout: vi.fn() }) }));
// Exercise the real gate with an eligible learner; access-denial cases live in
// StudioEligibilityGate.test.tsx. All other reads retain their existing mocks.
vi.mock('@/api/learnerRead', async original => {
  const actual = await original<typeof import('@/api/learnerRead')>();
  return { ...actual, readLearnerJson: (path: string, options?: Parameters<typeof actual.readLearnerJson>[1]) =>
    /^\/learner_api\/studio\/(commercial|apprenticeship)\/\d+\/eligibility\/$/.test(path)
      ? Promise.resolve({ eligible: true, moduleId: 'Module One' })
      : actual.readLearnerJson(path, options) };
});
// The reminder bell is unrelated to embedding the calendar. Keep all its reads out of this test.
vi.mock('../reminders/StudioRemindersProvider', () => ({ StudioRemindersProvider: ({ children }: { children: ReactNode }) => children }));
vi.mock('../reminders/StudioReminderSummary', () => ({ StudioReminderBell: () => null }));
vi.mock('@/api/learnerCalendar', async original => ({
  ukOffsetForDate: (await original<typeof import('@/api/learnerCalendar')>()).ukOffsetForDate,
  fetchLearnerCalendarEvents: vi.fn(),
  fetchLearnerCoach: vi.fn(async () => ({ coachName: 'Example Coach', coachEmail: 'coach@example.test' })),
  fetchCalendarConnections: vi.fn(async () => ({ connections: [] })),
  fetchPersonalCalendarAvailability: vi.fn(async () => ({ busy: [], errors: [], connectedProviders: [] })),
  fetchLearnerEventReviewInstance: vi.fn(async () => ({ instance: null })),
  fetchCoachSessionSlots: vi.fn(async () => ['09:00', '10:00']),
  fetchReviewSlots: vi.fn(async () => ['09:00', '10:00']),
  bookLearnerCalendarSession: vi.fn(), rescheduleLearnerCalendarSession: vi.fn(), cancelLearnerCalendarSession: vi.fn(),
  fetchLearnerMeetingArtifacts: vi.fn(), learnerMeetingArtifactContentUrl: vi.fn(), saveLearnerEventReviewAnswers: vi.fn(),
  startCalendarOAuth: vi.fn(), connectCredentialCalendar: vi.fn(), disconnectPersonalCalendar: vi.fn(),
}));
vi.mock('@/api/reviewHistory', () => ({ fetchReviewHistory: vi.fn(async () => ({ reviews: [] })) }));
vi.mock('@/api/reviewSessions', () => ({ fetchLearnerReviewSessions: vi.fn() }));
vi.mock('@/api/meetingAttendance', () => ({ fetchMeetingAttendance: vi.fn(async () => ({ sessions: [] })) }));

function WeekDestination({ calendarPath }: { calendarPath: string }) {
  const { pathname } = useLocation();
  return <><h1>Week destination</h1><p role="status">{pathname}</p><Link to={calendarPath}>Open calendar</Link></>;
}

function view(path = '/studio/calendar?date=2026-09-23', initialPath = path) {
  window.history.replaceState({}, '', path);
  const matches = matchRoutes<RouteObject>(routes, path);
  const parent = matches?.at(-2)?.route;
  const calendar = matches?.at(-1)?.route;
  expect(calendar?.path).toBe('calendar');
  return render(<MemoryRouter initialEntries={[initialPath]}><Suspense fallback={<p>Loading route</p>}><Routes>
    <Route path={parent?.path} element={parent?.element}>
      <Route index element={<WeekDestination calendarPath={path} />} />
      <Route path="week/:moduleId/:weekId" element={<WeekDestination calendarPath={path} />} />
      <Route path="calendar" element={calendar?.element} />
    </Route>
  </Routes></Suspense></MemoryRouter>);
}

// Compile the lazy route modules before timing UI assertions on a cold Vitest worker.
beforeAll(async () => {
  await Promise.all([import('./StudioCalendarPage'), import('../shell/StudioLayout')]);
});

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  session.account = { id: 42, role: 'learner', subjectId: 125, learnerType: 'commercial', displayName: 'Calendar Learner' };
  rememberSignedInLearner('learner', 125, 'commercial');
  vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Unexpected live request'); }));
  vi.mocked(fetchLearnerReviewSessions).mockImplementation(async (kind, id) => ({ learner: { kind, id: Number(id) }, events: [] }));
  vi.mocked(fetchLearnerCalendarEvents).mockImplementation(async (kind, id) => ({
    learner: { kind, id: Number(id) }, events: [{
      id: 'studio-session', eventKey: 'catch-up:123', title: 'Calendar parity session', source: 'catch-up',
      type: 'coaching', status: 'scheduled', sequence: 0, targetDate: '2026-09-23', date: '2026-09-23',
      scheduledDate: '2026-09-23', scheduledTime: '10:00', durationMinutes: 60,
      coachName: 'Example Coach', coachEmail: 'coach@example.test', meetingProvider: 'teams',
      meetingLink: 'https://teams.example.test/session', notes: '', invited: true,
    }],
  }));
});
afterEach(() => {
  cleanup();
  rememberSignedInLearner(undefined, undefined);
  localStorage.clear();
  window.history.replaceState({}, '', '/');
  vi.unstubAllGlobals();
});

describe('Studio calendar parity with Tab View', () => {
  it.each([
    ['2026-10-24', 'Saturday, 24 October 2026', '11:00'],
    ['2026-10-25', 'Sunday, 25 October 2026', '12:00'],
  ])('shows the same booked occurrence date in both views on %s', async (day, label, utcClock) => {
    const { LearnerCalendarContent } = await import('@/pages/learner/calendar/page');
    vi.mocked(fetchLearnerCalendarEvents).mockImplementation(async (kind, id) => ({
      learner: { kind, id: Number(id) }, events: [{
        id: 'occurrence-parity', eventKey: 'live-session-synthetic-1', occurrenceId: 'synthetic-occurrence',
        title: 'Occurrence parity lesson', source: 'live-session', type: 'live-session', status: 'scheduled',
        sequence: 1, date: day, scheduledDate: day, targetDate: '2026-10-01', scheduledTime: '12:00',
        timeZone: 'Europe/London', startsAt: `${day}T${utcClock}:00+00:00`,
        endsAt: `${day}T${Number(utcClock.slice(0, 2)) + 1}:00:00+00:00`,
        durationMinutes: 60, meetingLink: 'https://teams.example.test/occurrence',
        coachName: '', coachEmail: '', meetingProvider: 'Microsoft Teams', notes: '',
      }],
    }));
    for (const base of ['/learner', '/studio']) {
      const path = `${base}/calendar?date=${day}`;
      if (base === '/studio') {
        view(path);
      } else {
        window.history.replaceState({}, '', path);
        render(<MemoryRouter initialEntries={[path]}><LearnerCalendarContent /></MemoryRouter>);
      }
      fireEvent.click((await screen.findAllByRole('button', { name: /Occurrence parity lesson/ }))[0]);
      expect(await screen.findByText(label)).toBeVisible();
      expect(screen.getAllByText(/12:00.*13:00/).length).toBeGreaterThan(0);
      cleanup();
    }
  });

  it.each(['/studio', '/studio/commercial/456', '/studio/apprenticeship/456'])(
    'returns to the current week after opening %s/calendar directly', async base => {
      if (base !== '/studio') {
        session.account.role = 'staff';
        session.account.subjectId = null;
        rememberSignedInLearner('staff', undefined, undefined, 'staff-42');
      }
      view(`${base}/calendar?date=2026-09-23`);
      fireEvent.click(await screen.findByRole('button', { name: 'Back to Week' }));
      expect(await screen.findByRole('heading', { name: 'Week destination' })).toBeVisible();
      expect(screen.getByRole('status')).toHaveTextContent(base);
      expect(bookLearnerCalendarSession).not.toHaveBeenCalled();
    },
  );

  it.each(['/studio', '/studio/commercial/456', '/studio/apprenticeship/456'])(
    'returns to the last selected week within %s', async base => {
      if (base !== '/studio') {
        session.account.role = 'staff';
        session.account.subjectId = null;
        rememberSignedInLearner('staff', undefined, undefined, 'staff-42');
      }
      const weekPath = `${base}/week/Module%20One/slot%3AModule%20One%3A2`;
      view(`${base}/calendar?date=2026-09-23`, weekPath);
      fireEvent.click(await screen.findByRole('link', { name: 'Open calendar' }));
      fireEvent.click(await screen.findByRole('button', { name: 'Back to Week' }));
      expect(await screen.findByRole('heading', { name: 'Week destination' })).toBeVisible();
      expect(screen.getByRole('status')).toHaveTextContent(weekPath);
      expect(bookLearnerCalendarSession).not.toHaveBeenCalled();
    },
  );

  it.each(['mcr', 'progress-review'])('uses the shared Studio action for an ended %s occurrence', async source => {
    const original = vi.mocked(fetchLearnerCalendarEvents).getMockImplementation()!;
    vi.mocked(fetchLearnerCalendarEvents).mockImplementation(async (...args) => {
      const result = await original(...args);
      return { ...result, events: result.events.map(event => ({ ...event, source, reviewAttendance: 'missed' as const })) };
    });
    if (source === 'progress-review') vi.mocked(fetchLearnerReviewSessions).mockImplementation((kind, id) => fetchLearnerCalendarEvents(kind, id));
    view();
    const cards = await screen.findAllByRole('button', { name: /Calendar parity session/ }, { timeout: 5000 });
    fireEvent.click(cards[0]);
    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByRole('button', { name: 'Reschedule' })).toBeVisible();
    expect(within(dialog).queryByRole('link', { name: 'Join Meeting' })).not.toBeInTheDocument();
    expect(bookLearnerCalendarSession).not.toHaveBeenCalled();
  });
  it.each([false, true])('themes default selected-day live cards while preserving custom colours (%s)', async custom => {
    const existing = vi.mocked(fetchLearnerCalendarEvents).getMockImplementation()!;
    vi.mocked(fetchLearnerCalendarEvents).mockImplementation(async (...args) => {
      const result = await existing(...args);
      return { ...result, events: result.events.map(event => ({ ...event, source: 'live-session', type: 'live-session' })) };
    });
    const colours = cloneCalendarColors(DEFAULT_CALENDAR_COLORS);
    if (custom) {
      colours.meetingTypes['live-session'] = { accent: '#123456', background: '#FEDCBA' };
      saveCalendarColors('learner:commercial:125', colours);
    }
    view();
    await screen.findAllByRole('button', { name: /Calendar parity session/ });
    const card = screen.getAllByRole('button', { name: /Calendar parity session/ })
      .find(element => element.querySelector('[data-calendar-meeting-dot]'))!;
    expect(card).toBeVisible();
    if (custom) expect(card).not.toHaveAttribute('data-calendar-default-live-colour');
    else expect(card).toHaveAttribute('data-calendar-default-live-colour', 'true');
    // Original inline preferences remain intact for Tab View and custom colours.
    expect(card).toHaveStyle({ backgroundColor: colours.meetingTypes['live-session'].background });
    expect(within(card).getByLabelText('Scheduled status')).toHaveStyle({ backgroundColor: colours.statuses.scheduled.background });
    expect(bookLearnerCalendarSession).not.toHaveBeenCalled();
  });

  it('renders the actual calendar inside one Studio shell and preserves its controls', async () => {
    view();
    expect(await screen.findByRole('heading', { name: 'My Calendar' })).toBeVisible();
    expect(await screen.findAllByRole('button', { name: /Calendar parity session/ })).not.toHaveLength(0);
    expect(screen.getAllByRole('main')).toHaveLength(1);
    expect(screen.getByRole('banner', { name: 'Studio workspace' })).toHaveTextContent('Calendar');
    expect(screen.queryByText('Continue to Calendar in Tab View')).not.toBeInTheDocument();
    expect(readLearningViewSelection(42)).toBe('studio');
    for (const mode of ['Week', 'Day', 'Month']) {
      fireEvent.click(screen.getByRole('button', { name: mode }));
      expect(screen.getByRole('button', { name: `Next ${mode.toLowerCase()}` })).toBeVisible();
    }
    fireEvent.click(screen.getByRole('button', { name: 'More' }));
    expect(screen.getByRole('menuitem', { name: 'Export All Events' })).toBeVisible();
    expect(screen.getByRole('menuitem', { name: 'Connect Personal Calendar' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'More' }));
    fireEvent.click(screen.getByRole('button', { name: 'Book Coach Session' }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByRole('button', { name: 'Book Session' })).toBeVisible();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close booking dialog' }));
    expect(bookLearnerCalendarSession).not.toHaveBeenCalled();
  });

  it.each(['commercial', 'apprenticeship'] as const)('uses the signed-in %s learner despite conflicting query parameters', async kind => {
    session.account.learnerType = kind;
    rememberSignedInLearner('learner', 125, kind);
    view('/studio/calendar?kind=apprenticeship&learner=999&date=2026-09-23');
    await screen.findByRole('heading', { name: 'My Calendar' });
    await waitFor(() => expect(fetchLearnerCalendarEvents).toHaveBeenCalled());
    for (const call of vi.mocked(fetchLearnerCalendarEvents).mock.calls) expect(call.slice(0, 2)).toEqual([kind, '125']);
  });

  it.each(['commercial', 'apprenticeship'] as const)('uses the explicit %s staff preview identity', async kind => {
    session.account.role = 'staff';
    session.account.subjectId = null;
    rememberSignedInLearner('staff', undefined, undefined, 'staff-42');
    view(`/studio/${kind}/456/calendar?kind=commercial&learner=999&date=2026-09-23`);
    await screen.findByRole('heading', { name: 'My Calendar' });
    await waitFor(() => expect(fetchLearnerCalendarEvents).toHaveBeenCalled());
    for (const call of vi.mocked(fetchLearnerCalendarEvents).mock.calls) expect(call.slice(0, 2)).toEqual([kind, '456']);
    expect(screen.getByRole('banner', { name: 'Studio workspace' })).toHaveTextContent('Calendar');
    fireEvent.click(screen.getByRole('button', { name: 'Open Studio navigation' }));
    expect(screen.getByRole('link', { name: 'Calendar' })).toHaveAttribute('href', `/studio/${kind}/456/calendar`);
  });

  it('keeps the calendar error and retry inside Studio', async () => {
    vi.mocked(fetchLearnerCalendarEvents).mockRejectedValueOnce(new Error('Calendar unavailable'));
    view();
    expect(await screen.findByText(/Could not load your coaching sessions/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Retry calendar' }));
    expect(await screen.findAllByRole('button', { name: /Calendar parity session/ })).not.toHaveLength(0);
    expect(screen.queryByText(/Could not load your coaching sessions/)).not.toBeInTheDocument();
  });
});
