import { cleanup, render, screen, within } from '@testing-library/react';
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
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.clearAllMocks(); });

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

it.each(['commercial', 'apprenticeship'] as const)('keeps the %s Weeks rail and canonical records when opening comfortable reading', kind => {
  const real = fixture(null, 8);
  vi.mocked(useWeeklyLearning).mockReturnValue({ real, loading: false, loadError: null, refresh: vi.fn() });
  vi.mocked(useWeeklyLearningWeek).mockReturnValue({ data: { ...real, weekId: 'W1', moduleId: 'M1' }, loading: false, error: null, refresh: vi.fn() });
  render(<MemoryRouter><WeeklyLearningPlan kind={kind} learnerId="101" /></MemoryRouter>);
  expect(screen.getByRole('heading', { name: 'Weeks' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Try Studio view' })).not.toBeInTheDocument();
  expect(screen.getAllByRole('link', { name: /^View$/ })).toHaveLength(2);
  for (const link of screen.getAllByRole('link', { name: /^View$/ })) {
    expect(link).toHaveAttribute('href', expect.stringContaining(`/${kind}/101/`));
    expect(link).toHaveAttribute('href', expect.stringContaining('studio=1'));
  }
  expect(screen.getByText('Recorded hours unavailable')).toBeVisible();
  expect(screen.getByRole('heading', { name: real.weeks[0].title })).toBeVisible();
  expect(fetch).not.toHaveBeenCalled();
});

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
