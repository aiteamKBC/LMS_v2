import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import StudioHomePage from './StudioHomePage';
import type { WeeklyLearningDetail } from '@/api/weeklyLearning';

const mocks = vi.hoisted(() => ({ state: {} as Record<string, unknown> }));
vi.mock('./useStudioHome', () => ({ useStudioHome: () => mocks.state }));
vi.mock('../coaching/StudioCoachingSection', () => ({ StudioCoachingSection: () => <section aria-label="Coaching & Reviews">Meeting cards</section> }));
vi.mock('./StudioWeeklyPoster', () => ({ default: ({ poster }: { poster: { title: string; url: string } }) => <a href={poster.url}>View full poster: {poster.title}</a> }));
vi.mock('@/hooks/useLearnerMetrics', () => ({ useLearnerMetrics: () => ({ data: null, loading: false, error: '', refresh: vi.fn() }) }));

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
      selectedWeek: { weekId: 'M1:3', introduction: 'Compare organic and paid channels this week.', learningOutcomes: ['Compare channel strengths', 'Select a suitable channel'], summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 1, plannedOtjhHours: 2, untimedActivities: 1 }, liveSession: null, activities },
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

describe('Studio Home week-first presentation', () => {
  it('keeps the large coaching cards out of the week content', () => {
    mocks.state = state(); view();
    expect(screen.getByRole('heading', { name: 'Week introduction' })).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Coaching & Reviews' })).toBeNull();
  });
  it('adds the verified cover without removing progress or the original activity workflow', async () => {
    const base = state();
    mocks.state = { ...base, weekly: { ...base.weekly, real: { ...base.weekly.real, selectedWeek: {
      ...base.weekly.real.selectedWeek, activities: [...activities, { ...activities[0], id: 'POSTER', title: 'Assigned poster', sourceContentType: 'poster',
        studio: { poster: { url: '/curriculum_api/curriculum/uploads/poster.pdf', version: 'v1' } } }],
    } } } };
    view();
    expect(screen.getByRole('heading', { level: 1 })).toBeVisible();
    expect(screen.getByRole('progressbar', { name: 'Weekly progress' })).toBeVisible();
    expect(await screen.findByRole('link', { name: 'View full poster: Assigned poster' })).toHaveAttribute('href', '/curriculum_api/curriculum/uploads/poster.pdf');
    fireEvent.click(screen.getByText('2 other assigned activities'));
    expect(screen.getByRole('link', { name: 'Assigned poster' })).toHaveAttribute('href', '/studio/week/M1/slot%3AM1%3A3/activity/POSTER');
  });

  it.each([
    { actual: 1.25, planned: 8, expected: '1.25', untimed: 0 },
    { actual: 0, planned: 0, expected: '0', untimed: 1 },
    { actual: null, planned: 8, expected: '—', untimed: 0 },
    { actual: 10, planned: 8, expected: '10', untimed: 0 },
  ])('shows canonical weekly hours without deriving them from activity completion: $actual / $planned', ({ actual, planned, expected, untimed }) => {
    const base = state();
    mocks.state = { ...base, weekly: { ...base.weekly, real: { ...base.weekly.real, selectedWeek: {
      ...base.weekly.real.selectedWeek, summary: { ...base.weekly.real.selectedWeek.summary, otjhHours: actual, plannedOtjhHours: planned, untimedActivities: untimed },
    } } } };
    view();
    const card = within(screen.getByRole('region', { name: 'Weekly learning hours' }));
    expect(card.getByText(expected)).toBeVisible();
    expect(card.getByText(`/ ${planned} hrs`)).toBeVisible();
    expect(card.queryByText('Achieved hours unavailable') !== null).toBe(actual === null);
    expect(card.queryByText('Some activities have no planned duration.') !== null).toBe(untimed > 0);
    expect(screen.getByText('1 of 3 activities complete')).toBeVisible();
  });

  it('keeps explicit weekly cases accessible even when Point metadata fails', () => {
    const base = state();
    mocks.state = { ...base, weekly: { ...base.weekly, real: { ...base.weekly.real, selectedWeek: {
      ...base.weekly.real.selectedWeek, activities: [{ ...activities[0], id:'CASE', title:'Assigned case', sourceContentType:'case_reading' }],
    } } }, points: { ...base.points, data:null, error:'Unavailable' } };
    view();
    fireEvent.click(screen.getByText('1 other assigned activity'));
    expect(screen.getByRole('link',{name:'Assigned case'})).toHaveAttribute('href','/studio/week/M1/slot%3AM1%3A3/activity/CASE');
  });
  it('renders actual weekly titles and Studio-native actions without duplicating resources', () => {
    const base = state();
    mocks.state = { ...base, weekly: { ...base.weekly, real: { ...base.weekly.real, selectedWeek: {
      ...base.weekly.real.selectedWeek, activities: [
        { ...activities[0], id: 'SONG', title: 'Assigned weekly song', type: 'video', sourceContentType: 'song' },
        { ...activities[1], id: 'AUDIO', title: 'Assigned weekly podcast', type: 'video', sourceContentType: 'podcast' },
        { ...activities[0], id: 'BOOK', title: 'Assigned chapter', sourceContentType: 'chapter_reading' },
      ],
    } } }, points: { ...base.points, data: { weeks: { W3: { moduleId: 'M1', points: [
      { id: 'O', title: 'Live & Overview', componentIds: ['SONG', 'AUDIO', 'BOOK'] },
    ] } } } } };
    view();
    for (const [action, title, id] of [['Play', 'Assigned weekly song', 'SONG'], ['Listen', 'Assigned weekly podcast', 'AUDIO'], ['Read', 'Assigned chapter', 'BOOK']]) {
      expect(screen.getByRole('link', { name: `${action}: ${title}` })).toHaveAttribute('href', `/studio/week/M1/slot%3AM1%3A3/activity/${id}`);
      expect(screen.getAllByText(title)).toHaveLength(1);
    }
    expect(screen.queryByRole('link', { name: 'Open Live & Overview' })).toBeNull();
    expect(screen.queryByText(/other assigned activities/)).toBeNull();
  });

  it('opens the canonical selected week with outcomes and no dashboard intermediary', () => {
    mocks.state = state();
    view();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Organic vs. Paid Social Media');
    expect(screen.getByText('Compare organic and paid channels this week.')).toBeVisible();
    expect(screen.getByText('Compare channel strengths')).toBeVisible();
    expect(screen.getByRole('progressbar', { name: 'Weekly progress' })).toHaveAttribute('value', '33');
    expect(screen.getByText('1 of 3 activities complete')).toBeVisible();
    expect(screen.queryByText(/Welcome back|Open Week Overview|Upcoming learning/)).toBeNull();
    expect(screen.queryByRole('link', { name: 'All assigned learning' })).toBeNull();
    expect(screen.getByRole('combobox', { name: 'Choose a week' })).toHaveValue('slot:M1:3');
  });

  it('keeps all dedicated weekly sections before Points without promoting Point media', () => {
    mocks.state = state();
    view();
    const essentials = screen.getByRole('region', { name: 'Week essentials' });
    for (const title of ['Song of the Week', 'Podcast of the Week', 'Book Chapter']) {
      expect(within(essentials).getByRole('region', { name: title })).toBeVisible();
    }
    expect(within(essentials).queryByText('Assigned reading')).toBeNull();
    expect(within(essentials).queryByText('Assigned podcast')).toBeNull();
    expect(within(essentials).queryByRole('link')).toBeNull();
    expect(essentials.compareDocumentPosition(screen.getByRole('region', { name: "This week's Learning Points" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Open Understand organic and paid' })).toHaveAttribute('href', '/studio/week/M1/slot%3AM1%3A3/point/P1');
    expect(screen.getByText('1/1 activities complete')).toBeVisible();
  });

  it('shows all authored Points, including empty Points, without a second Week Overview', () => {
    const base = state();
    mocks.state = { ...base, points: { ...base.points, data: { weeks: { W3: { moduleId: 'M1', points: Array.from({ length: 9 }, (_, i) => ({ id: `P${i}`, title: `Authored Point ${i}`, componentIds: [] })) } } } } };
    view();
    expect(within(screen.getByRole('region', { name: "This week's Learning Points" })).getAllByRole('link', { name: /Open Authored/ })).toHaveLength(9);
    expect(screen.getByRole('link', { name: 'Open Authored Point 8' })).toBeVisible();
    expect(screen.getAllByText('0 activities')).toHaveLength(9);
  });

  it('keeps ungrouped activities accessible within Studio without fabricating a Point', () => {
    const base = state();
    mocks.state = { ...base, points: { ...base.points, data: null } };
    view();
    fireEvent.click(screen.getByText('3 other assigned activities'));
    expect(screen.getByRole('link', { name: 'Assigned reading' })).toHaveAttribute('href', '/studio/week/M1/slot%3AM1%3A3/activity/READ');
    expect(screen.queryByRole('link', { name: /Tab View/ })).toBeNull();
    expect(screen.queryByRole('link', { name: /Open other/ })).toBeNull();
  });

  it('preserves content availability and point-load retry', () => {
    const base = state();
    mocks.state = { ...base, weekly: { ...base.weekly, real: { ...base.weekly.real, selectedWeek: { ...base.weekly.real.selectedWeek, activities: [{ ...activities[0], contentAvailable: false }] } } }, points: { ...base.points, data: null, error: 'Unavailable' } };
    view();
    fireEvent.click(screen.getByText('1 other assigned activity'));
    expect(screen.queryByRole('link', { name: 'Assigned reading' })).toBeNull();
    expect(screen.getByText(/Assigned reading — content unavailable/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(base.points.refresh).toHaveBeenCalledOnce();
  });

  it('shows canonical empty current week rather than choosing a populated replacement', () => {
    const base = state();
    mocks.state = { ...base, weekly: { ...base.weekly, real: { ...base.weekly.real, selectedWeek: { ...base.weekly.real.selectedWeek, activities: [] }, weeks: [{ ...base.weekly.real.weeks[0], progress: 0, totalActivities: 0, completedActivities: 0 }] } }, points: { ...base.points, data: null } };
    view();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Organic vs. Paid Social Media');
    expect(screen.getByText('No authored Learning Points this week')).toBeVisible();
    expect(screen.getByText('0 of 0 activities complete')).toBeVisible();
  });

  it('waits for week data and shows an honest core error', () => {
    const base = state();
    mocks.state = { ...base, weekly: { ...base.weekly, real: null, loading: true } };
    const rendered = view();
    expect(screen.getByRole('status', { name: 'Loading your Studio learning' })).toBeVisible();
    mocks.state = { ...base, weekly: { ...base.weekly, real: null, loadError: 'Training Plan unavailable' } };
    rendered.rerender(<MemoryRouter><StudioHomePage /></MemoryRouter>);
    expect(screen.getByRole('alert')).toHaveTextContent('Training Plan unavailable');
    expect(screen.queryByRole('heading', { level: 1 })).toBeNull();
  });

  it('does not present learning without a verified learner identity', () => {
    mocks.state = state({ identity: null });
    view();
    expect(screen.getByRole('alert')).toHaveTextContent('verify the learner');
    expect(screen.queryByRole('combobox')).toBeNull();
  });
});

vi.mock('./studioHomeRead', () => ({ fetchStudioHome: vi.fn() }));

function secondModule(): WeeklyLearningDetail {
  const plan = state().weekly.real;
  return { ...plan, id: 'module-read', weeks: [{ ...plan.weeks[0], kind: 'live-session', attendance: 'upcoming', sessionState: 'upcoming', id: 'M2:1', moduleId: 'M2', title: 'Second module current week', weekId: 'W1', slotNumber: 1 }], selectedWeek: { ...plan.selectedWeek, weekId: 'M2:1', summary: { ...plan.selectedWeek.summary, otjhHours: 3, plannedOtjhHours: 6 }, activities: [] } };
}

it('loads the selected module through the canonical service while staying on Home', async () => {
  const { fetchStudioHome } = await import('./studioHomeRead');
  vi.mocked(fetchStudioHome).mockResolvedValue(secondModule());
  mocks.state = state();
  function Location() { return <output data-testid="module-location">{useLocation().pathname}</output>; }
  render(<MemoryRouter initialEntries={['/studio']}><StudioHomePage /><Location /></MemoryRouter>);
  fireEvent.change(screen.getByRole('combobox', { name: 'Choose a module' }), { target: { value: 'M2' } });
  await waitFor(() => expect(fetchStudioHome).toHaveBeenCalledWith('commercial', '125', { moduleId: 'M2', moduleNavigation: true, preferCurrent: true }));
  expect(await screen.findByRole('heading', { name: 'Second module current week' })).toBeVisible();
  const hours = within(screen.getByRole('region', { name: 'Weekly learning hours' }));
  expect(hours.getByText('3')).toBeVisible();
  expect(hours.getByText('/ 6 hrs')).toBeVisible();
  expect(screen.getByTestId('module-location')).toHaveTextContent('/studio');
  expect(screen.queryByRole('link', { name: 'Open Understand organic and paid' })).toBeNull();
  expect(within(screen.getByRole('combobox', { name: 'Choose a week' })).getAllByRole('option').map(option => option.textContent)).toEqual(['Second module current week']);
});

it.each(['/studio', '/studio/apprenticeship/126'])('offers every selected-module week in canonical order and keeps navigation inside %s', basePath => {
  const base = state();
  const week = base.weekly.real.weeks[0];
  const weeks = [
    { ...week, id: 'M1:1', slotNumber: 1, title: 'First assigned week' },
    week,
    { ...week, id: 'M1:7', slotNumber: 7, title: 'Last assigned week' },
    { ...week, id: 'M2:2', moduleId: 'M2', slotNumber: 2, title: 'Another module week' },
  ];
  mocks.state = { ...base, weekly: { ...base.weekly, real: { ...base.weekly.real, weeks } } };
  window.history.replaceState({}, '', basePath);
  function Location() { return <output data-testid="week-location">{useLocation().pathname}</output>; }
  render(<MemoryRouter initialEntries={[basePath]}><StudioHomePage /><Location /></MemoryRouter>);
  const chooser = screen.getByRole('combobox', { name: 'Choose a week' });
  expect(within(chooser).getAllByRole('option').map(option => option.textContent)).toEqual(weeks.slice(0, 3).map(row => row.title));
  expect(within(screen.getByRole('combobox', { name: 'Choose a module' })).getAllByRole('option').map(option => option.textContent)).toEqual(['Social Media', 'Marketing Impact']);
  fireEvent.change(chooser, { target: { value: 'slot:M1:7' } });
  expect(screen.getByTestId('week-location')).toHaveTextContent(`${basePath}/week/M1/slot%3AM1%3A7`);
  window.history.replaceState({}, '', '/');
});

it('retains the current week and allows retry when module loading fails', async () => {
  const { fetchStudioHome } = await import('./studioHomeRead');
  vi.mocked(fetchStudioHome).mockRejectedValueOnce(new Error('Module unavailable'));
  mocks.state = state();
  view();
  fireEvent.change(screen.getByRole('combobox', { name: 'Choose a module' }), { target: { value: 'M2' } });
  expect(await screen.findByRole('alert')).toHaveTextContent('Module unavailable');
  expect(screen.getByRole('combobox', { name: 'Choose a module' })).toHaveValue('M1');
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Organic vs. Paid');
  expect(screen.getByRole('combobox', { name: 'Choose a module' })).toBeEnabled();
});

it('ignores a pending module result after the learner identity changes', async () => {
  const { fetchStudioHome } = await import('./studioHomeRead');
  let resolve!: (plan: Awaited<ReturnType<typeof fetchStudioHome>>) => void;
  vi.mocked(fetchStudioHome).mockReturnValueOnce(new Promise(done => { resolve = done; }));
  mocks.state = state();
  const rendered = view();
  fireEvent.change(screen.getByRole('combobox', { name: 'Choose a module' }), { target: { value: 'M2' } });
  mocks.state = state({ identity: { kind: 'apprenticeship', id: '999' } });
  rendered.rerender(<MemoryRouter><StudioHomePage /></MemoryRouter>);
  resolve(secondModule());
  await waitFor(() => expect(screen.getByRole('combobox', { name: 'Choose a module' })).toBeEnabled());
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Organic vs. Paid');
  expect(screen.queryByText('Second module current week')).toBeNull();
});
