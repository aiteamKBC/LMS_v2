import type { ContextType, ReactNode } from 'react';
import { ReferenceLearningContext } from '@/features/studio/lovable/context';
import { readFileSync } from 'node:fs';
import { downloadAllICS } from '@/utils/ics-generator';
import { LearnerCalendarContent } from '@/pages/learner/calendar/page';
import StudioCalendarPage from '@/features/studio/calendar/StudioCalendarPage';
import type { LearnerCalendarEvent } from '@/api/learnerCalendar';
vi.mock('@/utils/ics-generator', async original => ({
  ...(await original<typeof import('@/utils/ics-generator')>()), downloadAllICS: vi.fn(),
}));
import { Suspense } from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { matchRoutes, MemoryRouter, Route, Routes, type RouteObject } from 'react-router-dom';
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
// The reminder bell is unrelated to embedding the calendar. Keep all its reads out of this test.
vi.mock('@/features/studio/reminders/StudioRemindersProvider', () => ({ StudioRemindersProvider: ({ children }: { children: ReactNode }) => children }));
vi.mock('@/features/studio/reminders/StudioReminderSummary', () => ({ StudioReminderBell: () => null }));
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

function view(path = '/studio/calendar?date=2026-09-23') {
  window.history.replaceState({}, '', path);
  const matches = matchRoutes<RouteObject>(routes, path);
  const parent = matches?.at(-2)?.route;
  const calendar = matches?.at(-1)?.route;
  expect(calendar?.path).toBe('calendar');
  return render(<MemoryRouter initialEntries={[path]}><Suspense fallback={<p>Loading route</p>}><Routes>
    <Route path={parent?.path} element={parent?.element}>
      <Route path="calendar" element={calendar?.element} />
    </Route>
  </Routes></Suspense></MemoryRouter>);
}

// Compile the lazy route modules before timing UI assertions on a cold Vitest worker.
beforeAll(async () => {
  await Promise.all([import('@/features/studio/calendar/StudioCalendarPage'), import('@/features/studio/shell/StudioLayout')]);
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


const population = JSON.parse(readFileSync(process.env.CALENDAR_POPULATION_FILE || '../docs/audits/calendar-render-population.json', 'utf8')) as { events: LearnerCalendarEvent[] }[];
if (population.length !== 537) throw new Error('Acceptance requires all 537 learner projections');
describe('Population Calendar date rendering', () => {
  it.each(population.map((row, index) => [index + 1, row.events] as const))('Tab and Studio preserve dates for projection %s', async (_index, events) => {
    const projected = events.filter(e => e.status !== 'cancelled');
    const exportable = projected.filter(e => ['scheduled', 'in-progress', 'completed'].includes(e.status) && e.scheduledTime && (!e.isTimeEstimated || Boolean(e.startsAt && e.endsAt)));
    vi.mocked(fetchLearnerCalendarEvents).mockImplementation(async (kind, id) => ({ learner: { kind, id: Number(id) }, events }));
    const snapshots: unknown[] = [];
    for (const Calendar of [LearnerCalendarContent, StudioCalendarPage]) {
      vi.mocked(downloadAllICS).mockClear();
      const day = projected[0]?.scheduledDate || projected[0]?.date || '2026-12-16';
      const path = `/learner/calendar?date=${day}`;
      window.history.replaceState({}, '', path);
      // The current Studio page reads its parent week-navigation context.
      // This fixture supplies that dependency; all calendar assertions remain.
      const workspace = { moduleId: null, weekId: null } as unknown as NonNullable<ContextType<typeof ReferenceLearningContext>>;
      render(<MemoryRouter initialEntries={[path]}><ReferenceLearningContext.Provider value={workspace}><Calendar /></ReferenceLearningContext.Provider></MemoryRouter>);
      await screen.findByRole('heading', { name: 'My Calendar' });
      if (projected.length) await screen.findAllByRole('button', { name: new RegExp(projected[0].title + '(?: |$)') });
      const labels = screen.queryAllByRole('button', { name: /Calendar occurrence/ }).map(el => el.textContent);
      fireEvent.click(screen.getByRole('button', { name: 'More' }));
      fireEvent.click(screen.getByRole('menuitem', { name: 'Export All Events' }));
      const exported = vi.mocked(downloadAllICS).mock.calls[0]?.[0] || [];
      expect(exported).toHaveLength(exportable.length);
      for (const item of exported) {
        const source = exportable.find(e => e.title === item.title)!;
        expect(item.isoDate).toBe(source.scheduledDate || source.date || source.targetDate);
        expect(item.startsAt).toBe(source.startsAt);
        expect(item.endsAt).toBe(source.endsAt);
        expect(item.time.split('\u2013')[0]).toBe(source.scheduledTime);
      }
      snapshots.push({ labels, exported });
      cleanup();
    }
    expect(snapshots[1]).toEqual(snapshots[0]);
  });
});
