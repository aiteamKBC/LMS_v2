import type { ReactNode } from 'react';
import type { CanonicalSelectedWeek } from '@/api/weeklyLearning';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import StudioActivityPage from './StudioActivityPage';

const mocks = vi.hoisted(() => ({ learning: {} as Record<string, unknown> }));
vi.mock('../home/useStudioHome', () => ({ useStudioHome: () => mocks.learning }));
// ST-07: readings open the Studio Reading Room (covered by its own suite).
vi.mock('../reading/StudioReadingRoom', () => ({
  StudioReadingRoom: (props: { componentId: string; title: string; navigation: Record<string, unknown>; relatedResources?: ReactNode }) => (
    <div data-testid="reading-room" data-component={props.componentId} data-navigation={JSON.stringify(props.navigation)}>{props.title}{props.relatedResources}</div>
  ),
}));
vi.mock('../media/StudioMediaRoom', () => ({
  StudioMediaRoom: (props: { componentId: string; navigation: Record<string, unknown>; relatedResources?: ReactNode }) => (
    <div data-testid="media-room" data-component={props.componentId} data-navigation={JSON.stringify(props.navigation)}>{props.relatedResources}</div>
  ),
}));
vi.mock('../assessment/StudioQuizRoom', () => ({
  StudioQuizRoom: (props: { componentId: string; quizId: number; navigation: Record<string, unknown> }) => (
    <div data-testid="quiz-room" data-component={props.componentId} data-quiz={props.quizId} data-navigation={JSON.stringify(props.navigation)} />
  ),
}));
vi.mock('../assessment/StudioReflectionRoom', () => ({
  StudioReflectionRoom: (props: { componentId: string; title: string; navigation: { pointHref: string; pointLabel: string } }) => (
    <div data-testid="reflection-room" data-component={props.componentId}><h1>{props.title}</h1><a href={props.navigation.pointHref}>{props.navigation.pointLabel}</a></div>
  ),
}));

const week = {
  id: 'M1:2', moduleId: 'M1', weekId: 'W2', weekNumber: 2, slotNumber: 2,
  kind: 'live-session', title: 'Week 2', startDate: '2026-12-01', endDate: '2026-12-07',
  status: 'current', progress: 50, completedActivities: 1, totalActivities: 2,
  attendance: 'unmarked', sessionState: 'unscheduled', holidayNote: '', holidays: [],
};
const activities: CanonicalSelectedWeek['activities'] = [
  { id: 'READ', title: 'Canonical reading', type: 'reading', isQuiz: false, status: 'completed', expectedHours: 1, actualHours: 1, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true },
  { id: 'TASK', title: 'Canonical task', type: 'activity', isQuiz: false, status: 'completed', expectedHours: 1, actualHours: 1, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true },
  { id: 'OTHER', title: 'Ungrouped reflection', type: 'reflection', isQuiz: false, status: 'not-started', expectedHours: null, actualHours: null, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true },
];

function prepare() {
  mocks.learning = {
    identity: { kind: 'commercial', id: '125' },
    weekly: { real: { modules: [{ id: 'M1', title: 'Social Media' }], weeks: [week], selectedWeek: { weekId: week.id, introduction: '', learningOutcomes: [], summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 1, plannedOtjhHours: 2, untimedActivities: 0 }, liveSession: null, activities } }, loading: false, loadError: null, refresh: vi.fn() },
    points: { data: { weeks: { W2: { moduleId: 'M1', points: [{ id: 'P1', title: 'Channel choices', componentIds: ['READ', 'TASK'] }] } } }, error: '', loading: false, refresh: vi.fn() },
  };
}

function selectedWeek() {
  return (mocks.learning.weekly as { real: { selectedWeek: CanonicalSelectedWeek } }).real.selectedWeek;
}

function view(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/studio/week/:moduleId/:weekId/point/:pointId/activity/:activityId" element={<StudioActivityPage />} />
    <Route path="/studio/week/:moduleId/:weekId/activity/:activityId" element={<StudioActivityPage />} />
    <Route path="/studio/:kind/:learnerId/week/:moduleId/:weekId/activity/:activityId" element={<StudioActivityPage />} />
  </Routes></MemoryRouter>);
}

afterEach(() => { cleanup(); window.history.replaceState({}, '', '/'); });

it('routes the assigned quiz with its canonical component and quiz identifiers', () => {
  prepare();
  selectedWeek().activities = activities.map(activity => activity.id === 'TASK' ? { ...activity, isQuiz: true, quizId: 17 } : { ...activity });
  view('/studio/week/M1/slot%3AM1%3A2/point/P1/activity/TASK');
  expect(screen.getByTestId('quiz-room')).toHaveAttribute('data-component', 'TASK');
  expect(screen.getByTestId('quiz-room')).toHaveAttribute('data-quiz', '17');
  expect(screen.queryByRole('link', { name: /Open in Tab View/ })).toBeNull();
});

it('opens a standalone ungrouped reflection inside Studio', () => {
  prepare();
  view('/studio/week/M1/slot%3AM1%3A2/activity/OTHER');
  expect(screen.getByTestId('reflection-room')).toHaveAttribute('data-component', 'OTHER');
  expect(screen.queryByRole('link', { name: /Open in Tab View/ })).toBeNull();
});

it.each(['video', 'podcast', 'audio'])('opens assigned %s directly in Studio with canonical navigation', type => {
  prepare();
  selectedWeek().activities = activities.map(activity => activity.id === 'TASK' ? { ...activity, type } : { ...activity });
  view('/studio/week/M1/slot%3AM1%3A2/point/P1/activity/TASK');
  expect(screen.getByTestId('media-room')).toHaveAttribute('data-component', 'TASK');
  expect(JSON.parse(screen.getByTestId('media-room').getAttribute('data-navigation')!)).toMatchObject({ pointLabel: 'Channel choices', previous: { title: 'Canonical reading' } });
  expect(screen.queryByRole('link', { name: /Open in Tab View/ })).toBeNull();
});

it('supports direct ungrouped audio routes and refuses an invented Point membership', () => {
  prepare();
  selectedWeek().activities = activities.map(activity => activity.id === 'OTHER' ? { ...activity, type: 'audio' } : { ...activity });
  const direct = view('/studio/week/M1/slot%3AM1%3A2/activity/OTHER');
  expect(screen.getByTestId('media-room')).toHaveAttribute('data-component', 'OTHER');
  direct.unmount();
  view('/studio/week/M1/slot%3AM1%3A2/point/P1/activity/OTHER');
  expect(screen.queryByTestId('media-room')).toBeNull();
  expect(screen.getByRole('heading', { name: 'This assigned activity is not available' })).toBeVisible();
});

describe('Studio activity foundation', () => {
  it('validates a Point activity and delegates to the canonical Tab View route', () => {
    prepare();
    view('/studio/week/M1/slot%3AM1%3A2/point/P1/activity/TASK');
    expect(screen.getByRole('heading', { name: 'Canonical task' })).toBeVisible();
    expect(screen.getAllByText('Completed').length).toBeGreaterThanOrEqual(1);
    const link = screen.getByRole('link', { name: /Open in Tab View/ });
    expect(link).toHaveAttribute('href', '/learner/component/commercial/125/TASK?week=Week%202');
    expect(link).toHaveAttribute('target', '_blank');
  });

  it('opens an assigned reading in the Studio Reading Room with Point navigation', () => {
    prepare();
    view('/studio/week/M1/slot%3AM1%3A2/point/P1/activity/READ');
    const room = screen.getByTestId('reading-room');
    expect(room).toHaveAttribute('data-component', 'READ');
    const navigation = JSON.parse(room.getAttribute('data-navigation')!);
    expect(navigation).toMatchObject({
      pointLabel: 'Channel choices',
      eyebrow: 'Point 01 · Reading Room',
      completionHref: '/learner/component/commercial/125/READ?week=Week%202',
      next: { title: 'Canonical task' },
    });
    expect(navigation.previous).toBeUndefined();
    expect(screen.queryByRole('link', { name: /Open in Tab View/ })).toBeNull();
  });

  it('rejects a reading that is not a member of the requested Point', () => {
    prepare();
    (mocks.learning.points as { data: { weeks: { W2: { points: { componentIds: string[] }[] } } } }).data.weeks.W2.points[0].componentIds = ['TASK'];
    view('/studio/week/M1/slot%3AM1%3A2/point/P1/activity/READ');
    expect(screen.getByRole('heading', { name: 'This assigned activity is not available' })).toBeVisible();
    expect(screen.queryByTestId('reading-room')).toBeNull();
  });

  it('supports ungrouped activities without inventing a Point identity', () => {
    prepare();
    view('/studio/week/M1/slot%3AM1%3A2/activity/OTHER');
    expect(screen.getByRole('heading', { name: 'Ungrouped reflection' })).toBeVisible();
    expect(screen.getByRole('link', { name: 'Ungrouped activities' })).toBeVisible();
  });

  it('rejects an activity that is not in the canonical selected week', () => {
    prepare();
    view('/studio/week/M1/slot%3AM1%3A2/activity/NOT_ASSIGNED');
    expect(screen.getByRole('heading', { name: 'This assigned activity is not available' })).toBeVisible();
    expect(screen.queryByRole('link', { name: /Open in Tab View/ })).toBeNull();
  });
});

it('keeps the mounted reading through completion-driven week invalidation and refresh errors', () => {
  prepare();
  const page = view('/studio/week/M1/slot%3AM1%3A2/point/P1/activity/READ');
  const original = screen.getByTestId('reading-room');
  mocks.learning.weekly = { refresh: vi.fn(), real: null, loading: true, loadError: null };
  // Re-render the existing router without replacing the active route.
  page.rerender(<MemoryRouter initialEntries={['/studio/week/M1/slot%3AM1%3A2/point/P1/activity/READ']}><Routes>
    <Route path="/studio/week/:moduleId/:weekId/point/:pointId/activity/:activityId" element={<StudioActivityPage />} />
  </Routes></MemoryRouter>);
  expect(screen.getByTestId('reading-room')).toBe(original);
  expect(screen.getByRole('status')).toHaveTextContent('Refreshing');
  mocks.learning.weekly = { refresh: vi.fn(), real: null, loading: false, loadError: 'Overview unavailable' };
  page.rerender(<MemoryRouter initialEntries={['/studio/week/M1/slot%3AM1%3A2/point/P1/activity/READ']}><Routes>
    <Route path="/studio/week/:moduleId/:weekId/point/:pointId/activity/:activityId" element={<StudioActivityPage />} />
  </Routes></MemoryRouter>);
  expect(screen.getByTestId('reading-room')).toBe(original);
  expect(screen.getByRole('status')).toHaveTextContent('Overview unavailable');
});

function prepareWeeklyResources() {
  prepare();
  const selected = selectedWeek();
  selected.activities = [...activities,
    { ...activities[0], id: 'SONG', title: 'Weekly song', type: 'video', sourceContentType: 'song' },
    { ...activities[0], id: 'PODCAST', title: 'Weekly podcast', type: 'podcast', sourceContentType: 'podcast' },
    { ...activities[0], id: 'CHAPTER', title: 'Weekly chapter', type: 'reading', sourceContentType: 'chapter_reading' },
  ];
  return selected;
}

describe('reciprocal weekly resource cards', () => {
  it.each([
    ['PODCAST', 'media-room', 'Podcast of the Week', ['Song of the Week', 'Book Chapter']],
    ['SONG', 'media-room', 'Song of the Week', ['Podcast of the Week', 'Book Chapter']],
    ['CHAPTER', 'reading-room', 'Book Chapter', ['Song of the Week', 'Podcast of the Week']],
  ] as const)('shows the other weekly resources from %s', (id, engine, current, companions) => {
    prepareWeeklyResources();
    view(`/studio/week/M1/slot%3AM1%3A2/activity/${id}`);
    expect(screen.getByTestId(engine)).toHaveAttribute('data-component', id);
    const nav = within(screen.getByRole('navigation', { name: 'Other resources from this week' }));
    for (const label of companions) expect(nav.getByRole('region', { name: label })).toBeVisible();
    expect(nav.queryByRole('region', { name: current })).not.toBeInTheDocument();
    expect(nav.getAllByRole('link')).toHaveLength(2);
    expect(nav.queryByText('Canonical reading')).not.toBeInTheDocument();
  });

  it('switches between the actual assigned resources and updates the cards', () => {
    prepareWeeklyResources();
    view('/studio/week/M1/slot%3AM1%3A2/activity/PODCAST');
    fireEvent.click(screen.getByRole('link', { name: 'Read: Weekly chapter' }));
    expect(screen.getByTestId('reading-room')).toHaveAttribute('data-component', 'CHAPTER');
    expect(screen.queryByRole('link', { name: 'Read: Weekly chapter' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('link', { name: 'Play: Weekly song' }));
    expect(screen.getByTestId('media-room')).toHaveAttribute('data-component', 'SONG');
    expect(screen.getByRole('link', { name: 'Listen: Weekly podcast' })).toHaveAttribute('href', '/studio/week/M1/slot%3AM1%3A2/activity/PODCAST');
  });

  it('does not introduce weekly cards into a teaching Point or guess from a title', () => {
    const selected = prepareWeeklyResources();
    selected.activities = selected.activities.map(activity => activity.id === 'READ' ? { ...activity, title: 'Song of the Week' } : activity);
    view('/studio/week/M1/slot%3AM1%3A2/point/P1/activity/READ');
    expect(screen.queryByRole('navigation', { name: 'Other resources from this week' })).not.toBeInTheDocument();
  });

  it('does not render links for unavailable content or invent missing resources', () => {
    const selected = prepareWeeklyResources();
    selected.activities = selected.activities.filter(activity => activity.id !== 'SONG').map(activity => activity.id === 'CHAPTER' ? { ...activity, contentAvailable: false } : activity);
    view('/studio/week/M1/slot%3AM1%3A2/activity/PODCAST');
    const nav = within(screen.getByRole('navigation', { name: 'Other resources from this week' }));
    expect(nav.getByRole('region', { name: 'Book Chapter' })).toHaveTextContent('Content unavailable');
    expect(nav.queryByRole('link')).not.toBeInTheDocument();
    expect(nav.queryByRole('region', { name: 'Song of the Week' })).not.toBeInTheDocument();
  });

  it.each(['commercial', 'apprenticeship'])('preserves the explicit %s preview identity in every card', kind => {
    prepareWeeklyResources();
    const path = `/studio/${kind}/456/week/M1/slot%3AM1%3A2/activity/PODCAST`;
    window.history.replaceState({}, '', path);
    view(path);
    const links = within(screen.getByRole('navigation', { name: 'Other resources from this week' })).getAllByRole('link');
    for (const link of links) expect(link.getAttribute('href')).toMatch(new RegExp(`^/studio/${kind}/456/week/M1/slot%3AM1%3A2/activity/`));
  });

  it('keeps a lone weekly resource full width without an empty navigation panel', () => {
    const selected = prepareWeeklyResources();
    selected.activities = selected.activities.filter(activity => !['SONG', 'CHAPTER'].includes(activity.id));
    view('/studio/week/M1/slot%3AM1%3A2/activity/PODCAST');
    expect(screen.getByTestId('media-room')).toHaveAttribute('data-component', 'PODCAST');
    expect(screen.queryByRole('navigation', { name: 'Other resources from this week' })).not.toBeInTheDocument();
  });
});
