import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { WeeklyLearningDetail } from '@/api/weeklyLearning';
import { useWeeklyLearning, useWeeklyLearningWeek } from '@/hooks/useWeeklyLearning';
import { useCaseFileWeeklyLearning } from '@/features/coach/case-file/hooks/useCaseFileWeeklyLearning';
import { CaseFileWeeklyLearningTab } from '@/pages/coach/learner-case-file/tabs/CaseFileWeeklyLearningTab';
import { WeeklyLearningPlan } from './WeeklyLearningPlan';

vi.mock('@/hooks/useWeeklyLearning', () => ({ useWeeklyLearning: vi.fn(), useWeeklyLearningWeek: vi.fn() }));
vi.mock('@/features/coach/case-file/hooks/useCaseFileWeeklyLearning', () => ({ useCaseFileWeeklyLearning: vi.fn() }));
vi.mock('@/hooks/useWebPointPlan', () => ({ useWebPointPlan: () => ({ data: null, error: null }) }));

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Weekly presentation tests must not call an API'); }));
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); vi.clearAllMocks(); });

function fixture(actual: number | null, planned: number): WeeklyLearningDetail {
  return {
    id: '101', modules: [{ id: 'M1', title: 'Example module' }],
    weeks: [{ id: 'W1', weekId: 'W1', moduleId: 'M1', weekNumber: 1, slotNumber: 1,
      kind: 'live-session', title: 'Welcome, module guide and assessment resources',
      startDate: '2026-09-30', endDate: '2026-10-06', status: 'past', progress: 100,
      completedActivities: 2, totalActivities: 2, attendance: 'unmarked', sessionState: 'unmarked', holidayNote: '', holidays: [] }],
    selectedWeek: { weekId: 'W1', liveSession: null,
      summary: { ksbCount: 18, achievedKsbCount: 1, otjhHours: actual, plannedOtjhHours: planned, untimedActivities: 1 },
      activities: [
        { id: 'A1', title: 'Example recording', type: 'live session', actualHours: actual == null ? null : Math.max(0, actual - .1) },
        { id: 'A2', title: 'Example reading', type: 'reading', actualHours: actual == null ? null : Math.min(actual, .1) },
      ].map(activity => ({ ...activity, expectedHours: planned / 2, status: 'completed', isQuiz: false,
        durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: ['B1'], contentAvailable: true })),
    },
  };
}

describe.each(['learner', 'coach'] as const)('%s weekly OTJ hours', role => {
  it.each([
    { actual: 8.1, planned: 0, value: '8h 6m', caption: 'Recorded · No expected time set · 1 untimed', percent: null },
    { actual: 8.1, planned: 16, value: '50.63%', caption: '8h 6m of 16h hours · 1 untimed', percent: 50.63 },
    { actual: 0, planned: 8, value: '0%', caption: '0h of 8h hours · 1 untimed', percent: 0 },
    { actual: 0, planned: 0, value: '0h', caption: 'Recorded · No expected time set · 1 untimed', percent: null },
    { actual: null, planned: 8, value: '—', caption: 'Recorded hours unavailable', percent: null },
    { actual: null, planned: 0, value: '—', caption: 'Recorded hours unavailable', percent: null },
  ])('shows $actual recorded hours with a $planned hour target', ({ actual, planned, value, caption, percent }) => {
    const real = fixture(actual, planned);
    vi.mocked(useWeeklyLearning).mockReturnValue({ real, loading: false, loadError: null, refresh: vi.fn() });
    vi.mocked(useWeeklyLearningWeek).mockReturnValue({ data: { ...real, weekId: 'W1', moduleId: 'M1' },
      loading: false, error: null, refresh: vi.fn() });
    vi.mocked(useCaseFileWeeklyLearning).mockReturnValue({ data: real, error: null, refresh: vi.fn() });
    render(<MemoryRouter>{role === 'learner'
      ? <WeeklyLearningPlan kind="commercial" learnerId="101" />
      : <CaseFileWeeklyLearningTab kind="commercial" learnerId="101" />}</MemoryRouter>);

    const card = screen.getByText('OTJH this week').parentElement!.parentElement!;
    expect(within(card).getByText(value)).toBeVisible();
    expect(within(card).getByText(caption)).toBeVisible();
    const bar = within(card).getByRole('progressbar');
    if (percent == null) expect(bar).not.toHaveAttribute('aria-valuenow');
    else expect(bar).toHaveAttribute('aria-valuenow', String(percent));
    expect(screen.getByRole('heading', { name: 'Welcome, module guide and assessment resources' })).toBeVisible();
    if (actual === 8.1) {
      expect(within(screen.getByRole('row', { name: /Example recording/ })).getByTitle('Actual recorded time')).toHaveTextContent('8h');
      expect(within(screen.getByRole('row', { name: /Example reading/ })).getByTitle('Actual recorded time')).toHaveTextContent('6m');
    }
  });
});

function calendarFixture(): WeeklyLearningDetail {
  const real = fixture(2.5, 6);
  real.weeks = Array.from({ length: 10 }, (_, index) => {
    const start = new Date(Date.UTC(2026, 10, 23 + index * 7));
    const end = new Date(start.getTime() + 6 * 86_400_000);
    return { ...real.weeks[0], id: `M1:${index + 1}`, weekId: `W${index + 1}`,
      weekNumber: index + 1, slotNumber: index + 1, title: `Week ${index + 1}`,
      weekBoundaryMode: 'calendar', sessionCount: 2, status: index === 0 ? 'current' : 'upcoming',
      startDate: start.toISOString().slice(0, 10), endDate: end.toISOString().slice(0, 10) };
  });
  real.selectedWeek = { ...real.selectedWeek!, weekId: 'M1:1', liveSessions: [
    { id: 'MONDAY', title: 'Monday lecture', date: '2026-11-23', startTime: '10:00', endTime: '12:00',
      start: '2026-11-23T10:00:00Z', durationMinutes: 120, status: 'completed', sessionState: 'attended',
      attendance: 'present', joinUrl: 'https://example.test/monday' },
    { id: 'WEDNESDAY', title: 'Wednesday lecture', date: '2026-11-25', startTime: '10:00', endTime: '12:00',
      start: '2026-11-25T10:00:00Z', durationMinutes: 120, status: 'completed', sessionState: 'missed',
      attendance: 'absent', joinUrl: 'https://example.test/wednesday' },
  ] };
  real.selectedWeek.liveSession = real.selectedWeek.liveSessions![0];
  return real;
}

function calendarReads(real = calendarFixture()) {
  vi.mocked(useWeeklyLearning).mockReturnValue({ real, loading: false, loadError: null, refresh: vi.fn() });
  vi.mocked(useWeeklyLearningWeek).mockImplementation((_kind, _learner, _module, weekId) => {
    const number = Number(weekId?.split(':').at(-1) || 1);
    return { data: { ...real, moduleId: 'M1', weekId: weekId || 'slot:M1:1',
      selectedWeek: { ...real.selectedWeek!, weekId: `M1:${number}` } },
      loading: false, error: null, refresh: vi.fn() };
  });
}

describe('learner calendar weeks', () => {
  it('shows ten full weeks and keeps both meeting cards under the selected week', () => {
    calendarReads();
    render(<MemoryRouter><WeeklyLearningPlan kind="commercial" learnerId="101" /></MemoryRouter>);
    expect(screen.getAllByRole('button', { name: /^Week \d+\b/ })).toHaveLength(10);
    expect(screen.getAllByRole('heading', { name: 'Scheduled live session' })).toHaveLength(2);
    expect(screen.getByText('Monday lecture')).toBeVisible();
    expect(screen.getByText('Wednesday lecture')).toBeVisible();
    const fourth = screen.getByText('Week 4', { selector: 'span' }).closest('button')!;
    expect(within(fourth).getByText(/14 Dec 2026.*20 Dec 2026/)).toBeVisible();
    fireEvent.click(fourth);
    expect(screen.getByRole('heading', { name: 'Week 4', level: 2 })).toBeVisible();
    expect(vi.mocked(useWeeklyLearningWeek).mock.calls.at(-1)?.slice(0, 4))
      .toEqual(['commercial', '101', 'M1', 'slot:M1:4']);
    expect(fetch).not.toHaveBeenCalled();
  });

  it.each([
    ['2026-11-23T09:30:00Z', 'monday'],
    ['2026-11-25T09:30:00Z', 'wednesday'],
  ])('keeps the individual join window at %s', (now, target) => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(now));
    calendarReads();
    render(<MemoryRouter><WeeklyLearningPlan kind="commercial" learnerId="101" /></MemoryRouter>);
    expect(screen.getByRole('link', { name: 'Join session' })).toHaveAttribute('href', `https://example.test/${target}`);
    expect(screen.getByRole('button', { name: 'Join session' })).toBeDisabled();
  });

  it('keeps attended and missed session evidence separate', () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-11-26T12:00:00Z'));
    calendarReads();
    render(<MemoryRouter><WeeklyLearningPlan kind="apprenticeship" learnerId="101" /></MemoryRouter>);
    expect(screen.getByTitle('You attended this session.')).toBeDisabled();
    expect(screen.getByTitle('This session has ended.')).toBeDisabled();
    expect(screen.getByRole('img', { name: 'Week 1: learning week' })).toHaveAttribute('data-state', 'current');
  });

  it('keeps reading-week learning available when there are no meetings', () => {
    const real = calendarFixture();
    real.weeks[0] = { ...real.weeks[0], kind: 'reading-week', sessionCount: 0 };
    real.selectedWeek = { ...real.selectedWeek!, liveSession: null, liveSessions: [],
      activities: real.selectedWeek!.activities.filter(activity => activity.type === 'reading') };
    calendarReads(real);
    render(<MemoryRouter><WeeklyLearningPlan kind="commercial" learnerId="101" /></MemoryRouter>);
    expect(screen.getByText('No session this week')).toBeVisible();
    expect(screen.getByRole('row', { name: /Example reading/ })).toBeVisible();
    expect(screen.queryByText('Monday lecture')).not.toBeInTheDocument();
  });
});
