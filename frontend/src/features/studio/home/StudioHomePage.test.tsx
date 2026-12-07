import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import StudioHomePage from './StudioHomePage';

const mocks = vi.hoisted(() => ({ state: {} as Record<string, unknown> }));
vi.mock('./useStudioHome', () => ({ useStudioHome: () => mocks.state }));

const activities = [
  { id: 'READ', title: 'Assigned reading', type: 'reading', isQuiz: false, status: 'completed', expectedHours: 1, actualHours: 1, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true },
  { id: 'PODCAST', title: 'Assigned podcast', type: 'podcast', isQuiz: false, status: 'in-progress', expectedHours: 1, actualHours: 0, durationMinutes: 10, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true },
  { id: 'OTHER', title: 'Ungrouped reflection', type: 'reflection', isQuiz: false, status: 'not-started', expectedHours: null, actualHours: null, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true },
] as const;

function state(changes: Record<string, unknown> = {}) {
  return {
    identity: { kind: 'commercial', id: '125' },
    summary: { real: { name: 'Test Learner', programme: 'Marketing Executive Level 4' }, loading: false, loadError: null, refresh: vi.fn() },
    weekly: { real: {
      modules: [{ id: 'M1', title: 'Social Media' }, { id: 'M2', title: 'Marketing Impact' }],
      weeks: [{ id: 'M1:3', moduleId: 'M1', weekId: 'W3', weekNumber: 3, slotNumber: 3, kind: 'live-session', title: 'Week 3 · Organic vs. Paid Social Media', startDate: '2026-12-02', endDate: '2026-12-08', status: 'current', progress: 33, completedActivities: 1, totalActivities: 3, attendance: 'upcoming', sessionState: 'upcoming', holidayNote: '', holidays: [] }],
      selectedWeek: { weekId: 'M1:3', introduction: 'Compare organic and paid channels this week.', learningOutcomes: [], summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 1, plannedOtjhHours: 2, untimedActivities: 1 }, liveSession: null, activities },
    }, loading: false, loadError: null, refresh: vi.fn() },
    points: { data: { weeks: { W3: { moduleId: 'M1', points: [
      { id: 'P1', title: 'Understand organic and paid', componentIds: ['READ'] },
      { id: 'P2', title: 'Match channel to campaign goal', componentIds: ['PODCAST'] },
    ] } } }, error: '', loading: false, refresh: vi.fn() },
    upcoming: { data: { events: [
      { id: 'S1', type: 'session', title: 'Live social media workshop', date: '2026-12-08T10:00:00Z' },
      { id: 'A1', type: 'assignment', title: 'Campaign recommendation', date: '2026-12-10' },
    ] }, loading: false, error: '', refresh: vi.fn() },
    ...changes,
  };
}

function view() {
  return render(<MemoryRouter><StudioHomePage /></MemoryRouter>);
}

afterEach(cleanup);

describe('Studio Home curriculum integration', () => {
  it('renders canonical identity, programme, week introduction, resources, Points, upcoming learning and modules', () => {
    mocks.state = state();
    view();
    expect(screen.getByRole('heading', { name: 'Welcome back, Test.' })).toBeVisible();
    expect(screen.getByText('Marketing Executive Level 4')).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Week 3 · Organic vs. Paid Social Media' })).toBeVisible();
    expect(screen.getByText('Compare organic and paid channels this week.')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Open Assigned reading in Tab View (opens in a new tab)' }))
      .toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.getByText('Assigned podcast')).toBeVisible();
    const points = screen.getByRole('region', { name: 'Your learning points' });
    expect(within(points).getAllByRole('link').map(node => node.textContent)).toHaveLength(3);
    expect(screen.getByRole('link', { name: 'Open Understand organic and paid' }))
      .toHaveAttribute('href', '/studio/week/M1/slot%3AM1%3A3/point/P1');
    expect(screen.getByText('Live social media workshop')).toBeVisible();
    expect(screen.getByText('Campaign recommendation')).toBeVisible();
    expect(screen.getByText('Social Media')).toBeVisible();
    expect(screen.getByText('Marketing Impact')).toBeVisible();
  });

  it.each([
    [0, 3, 0, 'Start learning'],
    [1, 3, 33, 'Continue learning'],
    [3, 3, 100, 'Review completed week'],
    [0, 0, 0, 'Open week overview'],
  ])('uses the canonical week counts for Continue Learning (%s/%s)', (complete, total, progress, label) => {
    const base = state();
    const weekly = base.weekly as { real: { weeks: Record<string, unknown>[] } };
    mocks.state = state({ weekly: { ...(base.weekly as object), real: {
      ...(weekly.real as object),
      weeks: [{ ...weekly.real.weeks[0], completedActivities: complete, totalActivities: total, progress }],
    } } });
    view();
    expect(screen.getByRole('link', { name: label })).toHaveAttribute('href', '/studio/week/M1/slot%3AM1%3A3');
  });

  it('keeps canonical activities visible when Point grouping is unavailable or unconfigured', () => {
    const base = state();
    mocks.state = { ...base, points: { ...(base.points as object), data: null, error: 'Points unavailable' } };
    view();
    expect(screen.getByText(/Point grouping is temporarily unavailable/)).toBeVisible();
    expect(screen.getByRole('link', { name: 'Open other assigned activities' })).toBeVisible();
    expect(screen.getByText('3 activities')).toBeVisible();
  });

  it('preserves an authored empty Point without fabricating an activity', () => {
    const base = state();
    const weekly = base.weekly as { real: { selectedWeek: Record<string, unknown>; weeks: Record<string, unknown>[] } };
    mocks.state = state({
      weekly: { ...(base.weekly as object), real: { ...weekly.real,
        weeks: [{ ...weekly.real.weeks[0], completedActivities: 0, totalActivities: 0, progress: 0 }],
        selectedWeek: { ...weekly.real.selectedWeek, activities: [] },
      } },
      points: { ...(base.points as object), data: { weeks: { W3: { moduleId: 'M1', points: [
        { id: 'EMPTY', title: 'Prepare your campaign', componentIds: [] },
      ] } } } },
    });
    view();
    expect(screen.getByRole('link', { name: 'Open Prepare your campaign' })).toBeVisible();
    expect(screen.getByText('0 activities')).toBeVisible();
    expect(screen.queryByText('Assigned reading')).toBeNull();
  });

  it('omits an unnecessary upcoming card when the authorized projection is empty', () => {
    mocks.state = state({ upcoming: { data: { events: [] }, loading: false, error: '', refresh: vi.fn() } });
    view();
    expect(screen.queryByRole('heading', { name: 'Upcoming learning' })).toBeNull();
  });

  it('keeps upcoming failures local and retryable', () => {
    const refresh = vi.fn();
    mocks.state = state({ upcoming: { data: null, loading: false, error: 'Unavailable', refresh } });
    view();
    expect(screen.getByRole('alert')).toHaveTextContent('Some upcoming learning could not be loaded');
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(refresh).toHaveBeenCalledOnce();
    expect(screen.getByRole('heading', { name: 'Week 3 · Organic vs. Paid Social Media' })).toBeVisible();
  });

  it('shows an honest core error instead of fabricated learning data', () => {
    const base = state();
    mocks.state = { ...base, weekly: { ...(base.weekly as object), real: null, loadError: 'Training Plan unavailable' } };
    view();
    expect(screen.getByRole('alert')).toHaveTextContent('Training Plan unavailable');
    expect(screen.queryByText(/Week 3|33%|Social Media/)).toBeNull();
  });
});
