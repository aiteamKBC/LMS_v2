import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { useEffect } from 'react';
import type { WeeklyLearningDetail } from '@/api/weeklyLearning';
import StudioWeeklyPage from './StudioWeeklyPage';
import { referenceActivity, weekMatches } from './model';
import { posterPreview } from '../home/posterPreview';

const mocks = vi.hoisted(() => ({ state: {} as Record<string, unknown>, mounted: vi.fn(), unmounted: vi.fn(), details: vi.fn() }));
const account = vi.hoisted(() => ({ id: 'timer-test-account', role: 'staff', subjectId: 42, learnerType: 'commercial' }));
vi.mock('./context', () => ({ useReferenceStudio: () => mocks.state }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account } }) }));
vi.mock('./StudioWeeklyReadingTimer', () => ({ StudioWeeklyReadingTimer: () => null }));
vi.mock('./PointGuidance', () => ({ PointGuidance: () => null }));
vi.mock('../home/posterPreview', () => ({ posterPreview: vi.fn().mockResolvedValue('data:image/png;base64,Y292ZXI='), peekPosterPreview: vi.fn() }));
vi.mock('./StudioWeekCompletion', () => ({ StudioWeekCompletion: () => null }));
vi.mock('@/api/learnerDetail', () => ({ fetchLearnerDetail: (...args: unknown[]) => mocks.details(...args) }));
vi.mock('./studioGuidanceRead', () => ({ readStudioGuidance: (...args: unknown[]) => mocks.details(...args).then((data: object) => ({ resourceUrls: [], ...data })) }));
vi.mock('./QuizCard', () => ({ QuizCard: ({ activity, onOpen }: { activity: { id: string; title: string }; onOpen: () => void }) => <article data-component-id={activity.id}><button onClick={onOpen}>{activity.title}</button></article> }));
vi.mock('./StudioActivityHost', () => ({ StudioActivityHost: ({ activity, onClose }: { activity: { id: string }; onClose: () => void }) => {
  useEffect(() => { mocks.mounted(activity.id); return () => mocks.unmounted(activity.id); }, [activity.id]);
  return <section aria-label="Canonical activity"><p>{activity.id}</p><textarea aria-label="Unsaved response" /><button onClick={onClose}>Back to Week</button></section>;
} }));

const activity = { id: 'R1', title: 'Canonical reading', type: 'reading', isQuiz: false, status: 'completed' as const,
  expectedHours: 1, actualHours: 1, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true };
const plan: WeeklyLearningDetail = { id: '42', modules: [{ id: 'M1', title: 'Assigned module' }], weeks: [{ id: 'slot:M1:2', moduleId: 'M1', weekId: 'W2', slotNumber: 2, weekNumber: 2, kind: 'live-session', title: 'Assigned week', startDate: '2026-12-01', endDate: '2026-12-07', status: 'current', progress: 25, completedActivities: 1, totalActivities: 4, attendance: 'unmarked', sessionState: 'unmarked', holidayNote: '', holidays: [] }],
  selectedWeek: { weekId: 'slot:M1:2', introduction: 'Authored introduction', learningOutcomes: ['Authored outcome'], liveSession: null, summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 1, plannedOtjhHours: 4, untimedActivities: 0 }, activities: [activity,
    { ...activity, id: 'Q1', title: 'Canonical quiz', type: 'quiz', isQuiz: true, quizId: 7, status: 'not-started' },
    { ...activity, id: 'U1', title: 'Ungrouped reading', status: 'not-started' },
    { ...activity, id: 'CS', title: 'Authored case', sourceContentType: 'case_reading', status: 'not-started' }] } };
function state() { return { identity: { kind: 'commercial', id: '42' }, weekly: { real: plan, loading: false, loadError: null, refresh: vi.fn() }, points: { data: { weeks: { W2: { moduleId: 'M1', points: [{ id: 'P1', title: 'First Point', componentIds: ['R1','Q1'] }] } } }, loading: false, error: '', refresh: vi.fn() }, moduleId: 'M1', weekId: 'slot:M1:2', scrollPositions: { current: {} }, pageTimes: { current: new Map<string, number>() } }; }
function Location() { const l = useLocation(); return <output data-testid="location">{l.pathname}{l.search}</output>; }
function view(path = '/studio/week/M1/slot%3AM1%3A2') { return render(<MemoryRouter initialEntries={[path]}><Location /><Routes><Route path="/studio/week/:moduleId/:weekId" element={<StudioWeeklyPage />} /><Route path="/studio/week/:moduleId/:weekId/point/:pointId" element={<StudioWeeklyPage />} /><Route path="/studio/week/:moduleId/:weekId/activity/:activityId" element={<StudioWeeklyPage />} /><Route path="/studio/week/:moduleId/:weekId/point/:pointId/activity/:activityId" element={<StudioWeeklyPage />} /></Routes></MemoryRouter>); }
beforeEach(() => { localStorage.clear(); account.role = 'staff'; account.learnerType = 'commercial'; mocks.state = state(); vi.clearAllMocks(); mocks.details.mockResolvedValue({ components: [] }); vi.stubGlobal('scrollTo', vi.fn()); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

it.each(['commercial', 'apprenticeship'])('hides all filter controls under the saved presentation policy (%s)', kind => {
  const current = state();
  mocks.state = { ...current, identity: { kind, id: '42' }, weekly: { ...current.weekly,
    real: { ...plan, showRequiredActivitiesOnly: true } } };
  view('/studio/week/M1/slot%3AM1%3A2?requiredOnly=false&filter=all');
  expect(screen.queryByRole('group', { name: 'Activity filter' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'All activities' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Required only' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Show all activities' })).toBeNull();
  expect(screen.getByText('Showing required activities and related quizzes.')).toBeVisible();
});

it.each(['commercial', 'apprenticeship'])('keeps the monthly shortcuts at the page end even without a certificate (%s)', kind => {
  account.role = 'learner'; account.learnerType = kind;
  mocks.state = { ...state(), identity: { kind, id: '42' } };
  const page = view();
  const submission = screen.getByRole('link', { name: 'Monthly Submission' });
  expect(submission).toHaveAttribute('href', '/studio/assignments');
  expect(submission.closest('.studio-week-content')).toBeNull();
  expect(page.container.querySelector('main')?.lastElementChild).toContainElement(submission);
  expect(screen.getByRole('button', { name: 'Book MCM' })).toBeVisible();
  fireEvent.click(within(page.container.querySelector('[data-component-id="R1"]')!).getByRole('button', { name: 'Read' }));
  expect(screen.queryByRole('button', { name: 'Book MCM' })).toBeNull();
});

it('keeps monthly actions out of staff preview', () => {
  view();
  expect(screen.queryByRole('link', { name: 'Monthly Submission' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Book MCM' })).toBeNull();
});

it('shows the assigned-week loader while pending and a retry action for an actual failure', () => {
  const current = state();
  mocks.state = { ...current, weekly: { ...current.weekly, real: null, loading: true } };
  const page = view();
  expect(screen.getByRole('status', { name: /Loading your assigned week/ })).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
  mocks.state = { ...current, weekly: { ...current.weekly, real: null, loading: false, loadError: 'Could not reach the server.' } };
  page.rerender(<MemoryRouter><Location /><Routes><Route path="/studio/week/:moduleId/:weekId" element={<StudioWeeklyPage />} /></Routes></MemoryRouter>);
  expect(screen.getByRole('alert')).toHaveTextContent('Could not reach the server.');
  expect(screen.queryByRole('status', { name: /Loading your assigned week/ })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(current.weekly.refresh).toHaveBeenCalledOnce();
});

it.each([['commercial', true], ['apprenticeship', true], ['commercial', false]] as const)('merges only the exact session; recording readiness is authoritative (%s, %s)', async (kind, ready) => {
  const current = state();
  const moduleId = 'MOD-KBC-PMP-M01-SMR';
  const liveSession = { id: `O4:${moduleId}`, title: 'Session 4', date: '2026-10-28', startTime: '12:00', endTime: '14:00',
    start: '2026-10-28T12:00:00Z', durationMinutes: 120, status: 'completed', sessionState: 'unmarked' as const, attendance: 'unmarked' as const, joinUrl: null };
  const live = { ...activity, id: 'LIVE', title: 'Old introduction title', type: 'live_session', studio: { liveSession: {
    occurrenceId: 'O4', seriesId: 'SERIES', sessionNumber: 4, recordingReady: ready } } };
  const assigned = { ...plan, modules: [{ id: moduleId, title: 'Stakeholder' }], weeks: [{ ...plan.weeks[0], moduleId }],
    selectedWeek: { ...plan.selectedWeek!, liveSession, activities: [live,
      { ...live, id: 'OTHER', title: 'Separate session', studio: { liveSession: { ...live.studio.liveSession, occurrenceId: 'O5' } } }] } };
  const before = JSON.stringify(assigned);
  mocks.state = { ...current, moduleId, identity: { kind, id: '42' }, weekly: { ...current.weekly, real: assigned }, points: { ...current.points, data: null } };
  view(`/studio/week/${moduleId}/slot%3AM1%3A2`);
  expect(screen.getByText('Session 4')).toBeVisible();
  expect(screen.queryByText('Old introduction title')).toBeNull();
  expect(screen.getByText('Separate session')).toBeVisible();
  if (!ready) {
    expect(screen.queryByRole('button', { name: 'Watch recording' })).toBeNull();
    expect(JSON.stringify(assigned)).toBe(before);
    return;
  }
  fireEvent.click(screen.getByRole('button', { name: 'Watch recording' }));
  await screen.findByRole('region', { name: 'Canonical activity' });
  expect(mocks.mounted).toHaveBeenCalledWith('LIVE');
  expect(screen.getByTestId('location')).toHaveTextContent('?activity=LIVE');
  fireEvent.click(screen.getByRole('button', { name: 'Back to Week' }));
  expect(screen.queryByRole('region', { name: 'Canonical activity' })).toBeNull();
  expect(JSON.stringify(assigned)).toBe(before);
});

it.each(['commercial', 'apprenticeship'])('shows Reading Week cover without hiding or enabling its activity (%s)', async kind => {
  const current = state();
  const cover = { title: 'Reading Week', url: '/curriculum_api/curriculum/uploads/reading-cover.pdf', version: null };
  const assigned: WeeklyLearningDetail = { ...plan,
    weeks: [{ ...plan.weeks[0], id: 'reading:M1:2', kind: 'reading-week', title: 'Reading Week' }],
    selectedWeek: { ...plan.selectedWeek!, weekId: 'reading:M1:2', activities: [
      { ...activity, id: 'U1', title: 'Reading Material 1', contentAvailable: false, ...{ studio: { weeklyCover: cover } } },
    ] } };
  const before = JSON.stringify(assigned);
  mocks.state = { ...current, weekId: 'reading:M1:2', identity: { kind, id: '42' },
    weekly: { ...current.weekly, real: assigned }, points: { ...current.points, data: null } };
  const page = view('/studio/week/M1/reading%3AM1%3A2');
  expect(await screen.findByRole('img', { name: 'Reading Week' })).toBeVisible();
  expect(within(page.container.querySelector('figure')!).getByText('Reading Week')).toBeVisible();
  expect(screen.getByText('Reading Material 1')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Unavailable' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'View poster' }));
  expect(within(screen.getByRole('dialog')).getByRole('link', { name: 'Open original poster' })).toHaveAttribute('href', cover.url);
  expect(JSON.stringify(assigned)).toBe(before);
});

it.each([
  ['commercial', 'Week 00'], ['apprenticeship', 'Week 00'],
  ['commercial', 'London Master Class'], ['apprenticeship', 'London Master Class'],
])('shows an assigned Risk cover without replacing its learning activity (%s, %s)', async (kind, title) => {
  const current = state();
  const moduleId = 'MOD-20260916132543446957B40D238B7516';
  const cover = { title, url: '/curriculum_api/curriculum/uploads/risk-cover.pdf', version: null };
  const assigned: WeeklyLearningDetail = { ...plan,
    weeks: [{ ...plan.weeks[0], moduleId, title }],
    selectedWeek: { ...plan.selectedWeek!, activities: [
      { ...activity, id: 'U1', title: 'Existing learning material', contentAvailable: false, ...{ studio: { weeklyCover: cover } } },
    ] } };
  const before = JSON.stringify(assigned);
  mocks.state = { ...current, moduleId, identity: { kind, id: '42' },
    weekly: { ...current.weekly, real: assigned }, points: { ...current.points, data: null } };
  const page = view(`/studio/week/${moduleId}/slot%3AM1%3A2`);
  expect(await screen.findByRole('img', { name: title })).toBeVisible();
  expect(within(page.container.querySelector('figure')!).getByText(title)).toBeVisible();
  expect(screen.getByText('Existing learning material')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Unavailable' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'View poster' }));
  expect(within(screen.getByRole('dialog')).getByRole('link', { name: 'Open original poster' })).toHaveAttribute('href', cover.url);
  expect(JSON.stringify(assigned)).toBe(before);
});

it('does not enable decorative covers for unrelated ordinary weeks', () => {
  const current = state();
  mocks.state = { ...current, weekly: { ...current.weekly, real: { ...plan,
    selectedWeek: { ...plan.selectedWeek!, activities: [{ ...activity, ...{ studio: { weeklyCover: {
      title: 'Unrelated cover', url: '/curriculum_api/curriculum/uploads/other.pdf', version: null,
    } } } }] } } }, points: { ...current.points, data: null } };
  view();
  expect(screen.queryByRole('button', { name: 'View poster' })).toBeNull();
});

it.each(['commercial', 'apprenticeship'])('filters the whole week without changing progress or assigned data (%s)', kind => {
  const current = state();
  const activities = [
    { ...activity, expectedHours: 1 },
    { ...activity, id: 'Q1', title: 'Required Point quiz', type: 'quiz', isQuiz: true, expectedHours: 0, status: 'not-started' as const },
    { ...activity, id: 'OPTIONAL', title: 'Optional Point activity', type: 'video', expectedHours: 0, status: 'not-started' as const },
    { ...activity, id: 'CS', title: 'Optional case', sourceContentType: 'case_reading', expectedHours: 0 },
    { ...activity, id: 'EXTRA', title: 'Optional extra', expectedHours: null },
    { ...activity, id: 'SONG', title: 'Optional song', type: 'podcast', sourceContentType: 'song', expectedHours: 0 },
    { ...activity, id: 'CHAPTER', title: 'Required chapter', sourceContentType: 'chapter_reading', expectedHours: 1 },
  ];
  current.points.data.weeks.W2.points[0].componentIds.push('OPTIONAL');
  const assigned = { ...plan, selectedWeek: { ...plan.selectedWeek!, activities } };
  const original = JSON.stringify(assigned);
  mocks.state = { ...current, identity: { kind, id: '42' }, weekly: { ...current.weekly, real: assigned } };
  const page = view();
  const filters = screen.getByRole('group', { name: 'Activity filter' });
  expect(filters.compareDocumentPosition(screen.getByText('Companions for the week')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByRole('button', { name: 'All activities' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByText('1/3')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Required only' }));
  expect(screen.getByRole('button', { name: 'Required only' })).toHaveAttribute('aria-pressed', 'true');
  expect([...page.container.querySelectorAll('[data-component-id]')].map(el => el.getAttribute('data-component-id')).sort()).toEqual(['CHAPTER', 'Q1', 'R1']);
  // Under Required only, the Point counter follows the same required IDs.
  expect(screen.getByText('1/2')).toBeVisible();
  expect(screen.getByText('66.67%')).toBeVisible();
  expect(screen.getByText('2 of 3 required learning activities · 1 Learning Points')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Case study' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'All activities' }));
  expect(page.container.querySelectorAll('[data-component-id]')).toHaveLength(activities.length);
  expect(screen.getByText('66.67%')).toBeVisible();
  expect(JSON.stringify(assigned)).toBe(original);
});

it.each(['commercial', 'apprenticeship'])('excludes an explicitly optional Point quiz from required filtering and progress (%s)', kind => {
  const current = state();
  const optionalQuiz = { ...activity, id: 'Q1', title: 'Optional Point quiz', type: 'quiz', isQuiz: true,
    expectedHours: 0, status: 'not-started' as const, studio: { optionalQuiz: true } };
  const assigned = { ...plan, selectedWeek: { ...plan.selectedWeek!, activities: [activity, optionalQuiz] } };
  const before = JSON.stringify(assigned);
  mocks.state = { ...current, identity: { kind, id: '42' }, weekly: { ...current.weekly, real: assigned } };
  const page = view();
  expect(page.container.querySelector('[data-component-id="Q1"]')).not.toBeNull();
  expect(screen.getByText('1/2')).toBeVisible();
  expect(screen.getByText('1 of 1 required learning activities · 1 Learning Points')).toBeVisible();
  expect(within(screen.getByText('Weekly progress').parentElement!).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100');
  fireEvent.click(screen.getByRole('button', { name: 'Required only' }));
  expect(page.container.querySelector('[data-component-id="Q1"]')).toBeNull();
  expect(screen.getByText('1/1')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'All activities' }));
  expect(page.container.querySelector('[data-component-id="Q1"]')).not.toBeNull();
  expect(screen.getByText('1/2')).toBeVisible();
  expect(JSON.stringify(assigned)).toBe(before);
});

it.each(['commercial', 'apprenticeship'])('counts only required completion and refreshes the weekly card (%s)', kind => {
  const current = state();
  const activities = [
    activity,
    { ...activity, id: 'Q1', title: 'Required Point quiz', type: 'quiz', isQuiz: true, expectedHours: 0, status: 'not-started' as const },
    { ...activity, id: 'OPTIONAL-DONE', title: 'Optional completed reading', expectedHours: 0 },
    { ...activity, id: 'OPTIONAL-TODO', title: 'Optional unfinished reading', expectedHours: null, status: 'not-started' as const },
    { ...activity, id: 'OPTIONAL-VIDEO', title: 'Optional video', type: 'video', expectedHours: 1, optionalVideo: true },
    { ...activity, id: 'GUIDE', title: 'Navigation guidance', studio: { navigationOnly: true } },
  ];
  const assigned = { ...plan, selectedWeek: { ...plan.selectedWeek!, activities } };
  const original = JSON.stringify(assigned);
  mocks.state = { ...current, identity: { kind, id: '42' }, weekly: { ...current.weekly, real: assigned } };
  const page = view();
  const summary = screen.getByText('Weekly progress').parentElement!;
  expect(within(summary).getByText('50%')).toBeVisible();
  expect(within(summary).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '50');
  expect(screen.getByText('1 of 2 required learning activities · 1 Learning Points')).toBeVisible();
  const completed = { ...assigned, selectedWeek: { ...assigned.selectedWeek,
    activities: activities.map(a => a.id === 'Q1' ? { ...a, status: 'completed' as const } : a) } };
  mocks.state = { ...mocks.state, weekly: { ...current.weekly, real: completed } };
  page.rerender(<MemoryRouter><Location /><Routes><Route path="/studio/week/:moduleId/:weekId" element={<StudioWeeklyPage />} /></Routes></MemoryRouter>);
  expect(within(summary).getByText('100%')).toBeVisible();
  expect(within(summary).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100');
  expect(screen.getByText('2 of 2 required learning activities · 1 Learning Points')).toBeVisible();
  expect(JSON.stringify(assigned)).toBe(original);
});

it.each(['commercial', 'apprenticeship'])('does not let the weekly poster hold completed required progress below completion (%s)', async kind => {
  const current = state();
  current.points.data.weeks.W2.points = [];
  const poster = { ...activity, id: 'POSTER', title: 'Week poster', expectedHours: 0.05,
    sourceContentType: 'poster', status: 'not-started' as const,
    studio: { poster: { url: 'https://example.test/poster.pdf', version: null } } };
  const activities = [...Array.from({ length: 16 }, (_, index) => ({ ...activity, id: `DONE-${index}` })), poster];
  const assigned = { ...plan, selectedWeek: { ...plan.selectedWeek!, activities } };
  const original = JSON.stringify(assigned);
  mocks.state = { ...current, identity: { kind, id: '42' }, weekly: { ...current.weekly, real: assigned } };
  view();
  expect(await screen.findByRole('img', { name: 'Week poster' })).toBeVisible();
  expect(within(screen.getByText('Weekly progress').parentElement!).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100');
  expect(screen.getByText('16 of 16 required learning activities · 0 Learning Points')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Required only' }));
  expect(within(screen.getByText('Weekly progress').parentElement!).getByText('100%')).toBeVisible();
  expect(JSON.stringify(assigned)).toBe(original);
});

it('keeps an open optional activity mounted with its unsaved response when filtering', async () => {
  const current = state();
  mocks.state = { ...current, weekly: { ...current.weekly, real: { ...plan, selectedWeek: { ...plan.selectedWeek!, activities: [
    ...plan.selectedWeek!.activities,
    { ...activity, id: 'AUDIO', title: 'Optional audio', type: 'podcast', expectedHours: 0, status: 'not-started' },
  ] } } } };
  view();
  fireEvent.click(screen.getByRole('button', { name: 'Listen to Optional audio' }));
  await screen.findByRole('region', { name: 'Canonical activity' });
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Keep my draft' } });
  fireEvent.click(screen.getByRole('button', { name: 'Required only' }));
  expect(screen.getByRole('textbox')).toHaveValue('Keep my draft');
  expect(mocks.mounted).toHaveBeenCalledExactlyOnceWith('AUDIO');
  expect(mocks.unmounted).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Back to Week' }));
  expect(screen.queryByText('Optional audio')).toBeNull();
});

it('offers a way back to all activities when no activities have allocated hours', () => {
  const current = state();
  mocks.state = { ...current, weekly: { ...current.weekly, real: { ...plan, selectedWeek: { ...plan.selectedWeek!, activities: plan.selectedWeek!.activities.map(a => ({ ...a, expectedHours: null })) } } } };
  const page = view();
  expect(screen.getByText('0 of 0 required learning activities · 1 Learning Points')).toBeVisible();
  expect(within(screen.getByText('Weekly progress').parentElement!).getByText('0%')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Required only' }));
  expect(within(screen.getByRole('region', { name: 'Weekly activity filters' })).getByRole('status')).toHaveTextContent('No required activities in this week.');
  expect(page.container.querySelectorAll('[data-component-id]')).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: 'Show all activities' }));
  expect(page.container.querySelectorAll('[data-component-id]')).toHaveLength(4);
});

it('resets the filter when the learner changes', () => {
  const page = view();
  fireEvent.click(screen.getByRole('button', { name: 'Required only' }));
  mocks.state = { ...state(), identity: { kind: 'commercial', id: '43' } };
  page.rerender(<MemoryRouter><Location /><Routes><Route path="/studio/week/:moduleId/:weekId" element={<StudioWeeklyPage />} /></Routes></MemoryRouter>);
  expect(screen.getByRole('button', { name: 'All activities' })).toHaveAttribute('aria-pressed', 'true');
});

it('filters editorial overview and live activities and retains required ones', () => {
  const current = state();
  const moduleId = 'MOD-KBC-PMP-M01-SMR';
  const activities = [
    { ...activity, id: 'OV', title: 'Optional overview', type: 'video', expectedHours: 0, studio: { weeklyRole: 'chapter_overview' } },
    { ...activity, id: 'REQ-OV', title: 'Required overview', type: 'video', expectedHours: 1, studio: { weeklyRole: 'chapter_overview' } },
    { ...activity, id: 'LIVE', title: 'Optional session', type: 'live_session', expectedHours: 0 },
    { ...activity, id: 'REQ-LIVE', title: 'Required session', type: 'live_session', expectedHours: 1 },
  ];
  const assigned = { ...plan, modules: [{ id: moduleId, title: 'Assigned module' }], weeks: [{ ...plan.weeks[0], moduleId }], selectedWeek: { ...plan.selectedWeek!, activities } };
  mocks.state = { ...current, moduleId, weekly: { ...current.weekly, real: assigned }, points: { ...current.points, data: null } };
  const page = view(`/studio/week/${moduleId}/slot%3AM1%3A2`);
  fireEvent.click(screen.getByRole('button', { name: 'Required only' }));
  expect([...page.container.querySelectorAll('[data-component-id]')].map(el => el.getAttribute('data-component-id')).sort()).toEqual(['REQ-LIVE', 'REQ-OV']);
  fireEvent.click(screen.getByRole('button', { name: 'All activities' }));
  expect(page.container.querySelectorAll('[data-component-id]')).toHaveLength(4);
});

it.each([
  ['Week 11 | Monitoring risk and reliable controls', '11'],
  ['week 03: Monitoring risk', '03'],
  ['Week 11 – Monitoring risk', '11'],
  ['Monitoring risk', '13'],
  ['Reading week', '13'],
  ['Week 0 | Monitoring risk', '13'],
  ['Week 11.5 | Monitoring risk', '13'],
])('uses the authored week number only for the Studio heading: %s', (title, displayedNumber) => {
  const current = state();
  const canonicalId = 'slot:M1:13';
  const assigned: WeeklyLearningDetail = { ...plan,
    weeks: [{ ...plan.weeks[0], id: canonicalId, weekNumber: 13, slotNumber: 13, title }],
    selectedWeek: { ...plan.selectedWeek!, weekId: canonicalId },
  };
  const original = JSON.stringify(assigned);
  mocks.state = { ...current, weekId: canonicalId, weekly: { ...current.weekly, real: assigned } };
  view('/studio/week/M1/slot%3AM1%3A13');
  expect(screen.getByText(`· Week ${displayedNumber}`)).toBeVisible();
  expect(screen.getByRole('heading', { name: title })).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Canonical quiz' }));
  expect(screen.getByTestId('location').textContent).toBe('/studio/week/M1/slot%3AM1%3A13?activity=Q1');
  expect(JSON.stringify(assigned)).toBe(original);
});

it('opens and exits a local completed-week preview without changing canonical progress or mounting activity engines', () => {
  vi.stubEnv('DEV', true);
  const original = JSON.stringify(plan);
  view();
  fireEvent.click(screen.getByRole('button', { name: 'Preview completed week' }));
  expect(screen.getByTestId('location')).toHaveTextContent('?previewCompletedWeek=1');
  expect(screen.getByText('Development preview: completed week.')).toBeVisible();
  expect(screen.getAllByText('100%').length).toBeGreaterThan(0);
  expect(mocks.mounted).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Exit preview' }));
  expect(screen.getByTestId('location')).not.toHaveTextContent('previewCompletedWeek');
  expect(screen.getAllByText('25%').length).toBeGreaterThan(0);
  expect(JSON.stringify(plan)).toBe(original);
  expect(mocks.mounted).not.toHaveBeenCalled();
});

it.each(['/point/P1?tab=reading&previewCompletedWeek=1', '/activity/R1?previewCompletedWeek=1'])('retains safe preview mode through legacy route normalization (%s)', async suffix => {
  vi.stubEnv('DEV', true);
  view(`/studio/week/M1/slot%3AM1%3A2${suffix}`);
  await waitFor(() => expect(screen.getByTestId('location').textContent).toBe('/studio/week/M1/slot%3AM1%3A2?previewCompletedWeek=1'));
  expect(screen.getByRole('button', { name: 'Exit preview' })).toBeVisible();
  expect(mocks.mounted).not.toHaveBeenCalled();
});

it('does not expose the preview entry in a production build', () => {
  vi.stubEnv('DEV', false);
  view('/studio/week/M1/slot%3AM1%3A2?previewCompletedWeek=1');
  expect(screen.queryByRole('button', { name: 'Preview completed week' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Exit preview' })).toBeNull();
  expect(screen.getAllByText('25%').length).toBeGreaterThan(0);
});

it('pauses the display-only page clock when opening an activity and resumes on return', () => {
  vi.useFakeTimers();
  const visible = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  try {
    view();
    act(() => { vi.advanceTimersByTime(3000); });
    expect(screen.getByRole('timer')).toHaveTextContent('00:00:03');
    fireEvent.click(screen.getByRole('button', { name: 'Canonical quiz' }));
    expect(screen.getByText('Paused')).toBeVisible();
    act(() => { vi.advanceTimersByTime(10000); });
    expect(screen.getByRole('timer')).toHaveTextContent('00:00:03');
    fireEvent.click(screen.getByRole('button', { name: 'Back to Week' }));
    act(() => { vi.advanceTimersByTime(2000); });
    expect(screen.getByRole('timer')).toHaveTextContent('00:00:05');
    expect(screen.queryByText('Display only · not learning hours')).not.toBeInTheDocument();
    expect(mocks.mounted).toHaveBeenCalledExactlyOnceWith('Q1');
    expect(mocks.unmounted).toHaveBeenCalledExactlyOnceWith('Q1');
  } finally { cleanup(); visible.mockRestore(); vi.useRealTimers(); }
});

it('preserves every assigned identity once across Points, case study and ungrouped resources', () => {
  const page = view();
  expect(screen.getByRole('heading', { name: 'Assigned week' })).toBeVisible();
  expect(screen.getByText('Authored outcome')).toBeVisible();
  expect([...page.container.querySelectorAll('[data-component-id]')].map(el => el.getAttribute('data-component-id')).sort()).toEqual(['CS','Q1','R1','U1']);
  expect(mocks.mounted).not.toHaveBeenCalled();
});
it.each([true, false])('shows weekly slides in Essentials once while retaining Point decks and availability (%s)', async contentAvailable => {
  const current = state();
  const deck = { ...activity, id: 'SLIDES', title: 'Weekly teaching slides', type: 'powerpoint', expectedHours: 0, status: 'not-started' as const, contentAvailable };
  const pointDeck = { ...deck, id: 'POINT-SLIDES', title: 'Point-specific slides', contentAvailable: true };
  const numberedDeck = { ...deck, id: 'NUMBERED-SLIDES', title: 'Numbered Point slides', pointNumber: 2 };
  const sourcedDeck = { ...deck, id: 'SOURCED-SLIDES', title: 'Source-linked Point slides', sourceContentType: 'point_powerpoint' };
  const chapter = { ...activity, id: 'CHAPTER', title: 'Weekly chapter', sourceContentType: 'chapter_reading' };
  current.points.data.weeks.W2.points[0].componentIds.push(pointDeck.id);
  mocks.state = { ...current, weekly: { ...current.weekly, real: { ...plan, selectedWeek: { ...plan.selectedWeek!, activities: [...plan.selectedWeek!.activities, chapter, deck, pointDeck, numberedDeck, sourcedDeck] } } } };
  const page = view();
  const essentials = screen.getByRole('region', { name: 'Week Essentials' });
  const tile = within(essentials).getByRole('article', { name: 'PowerPoint of the Week' });
  expect(within(tile).getByText(deck.title)).toBeVisible();
  expect(within(essentials).getByText(chapter.title)).toBeVisible();
  expect(page.container.querySelectorAll('[data-component-id="SLIDES"]')).toHaveLength(1);
  for (const pointSlide of [pointDeck, numberedDeck, sourcedDeck]) {
    expect(within(essentials).queryByText(pointSlide.title)).toBeNull();
    expect(screen.getByText(pointSlide.title)).toBeVisible();
    expect(page.container.querySelectorAll(`[data-component-id="${pointSlide.id}"]`)).toHaveLength(1);
  }
  const open = within(tile).getByRole('button', { name: 'View slides' });
  expect(mocks.mounted).not.toHaveBeenCalled();
  if (contentAvailable) {
    fireEvent.click(open);
    expect(await screen.findByRole('region', { name: 'Canonical activity' })).toHaveTextContent(deck.id);
    expect(mocks.mounted).toHaveBeenCalledExactlyOnceWith(deck.id);
  } else {
    expect(open).toBeDisabled();
    expect(within(tile).getByText('Content unavailable')).toBeVisible();
  }
});
it('opens one selected activity without replacing the week and retains its edit buffer during invalidation', async () => {
  const page = view(); fireEvent.click(screen.getByRole('button', { name: 'Canonical quiz' }));
  expect(await screen.findByRole('region', { name: 'Canonical activity' })).toHaveTextContent('Q1');
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Keep my answer' } });
  const current = state(); mocks.state = { ...current, weekly: { ...current.weekly, real: null, loading: true } };
  page.rerender(<MemoryRouter><Location /><Routes><Route path="/studio/week/:moduleId/:weekId" element={<StudioWeeklyPage />} /></Routes></MemoryRouter>);
  expect(screen.getByRole('textbox')).toHaveValue('Keep my answer');
  expect(mocks.unmounted).not.toHaveBeenCalled();
  expect(mocks.mounted).toHaveBeenCalledOnce();
});

it.each([true, false])('places Stakeholder Essentials before live/overview/Points and opens canonical resources (%s)', async contentAvailable => {
  const current = state();
  const moduleId = 'MOD-KBC-PMP-M01-SMR';
  const week = { ...plan.weeks[0], moduleId, title: 'Week 05 — Leadership Sustainability and AI' };
  const roles = ['song', 'podcast', 'chapter_reading', 'teaching_slides', 'chapter_overview'] as const;
  const resources = roles.map(role => ({ ...activity, id: role, title: `Assigned ${role}`, sourceContentType: role,
    type: role === 'chapter_reading' ? 'reading' : role === 'teaching_slides' ? 'powerpoint' : 'video',
    status: 'not-started' as const, contentAvailable, studio: { weeklyRole: role } }));
  const live = { ...activity, id: 'LIVE', title: 'Assigned live session', type: 'live_session', status: 'not-started' as const };
  const selectedWeek = { ...plan.selectedWeek!, activities: [...plan.selectedWeek!.activities, ...resources, live] };
  const assigned = { ...plan, modules: [{ id: moduleId, title: 'Stakeholder Management & Reporting' }], weeks: [week], selectedWeek };
  const original = JSON.stringify(assigned);
  mocks.state = { ...current, moduleId, weekly: { ...current.weekly, real: assigned }, points: { ...current.points, data: { weeks: { W2: { moduleId, points: [
    { id: 'OVERVIEW', title: 'Live & Week Overview', componentIds: [...resources.map(a => a.id), live.id] },
    { id: 'P1', title: 'First Point', componentIds: ['R1', 'Q1'] },
  ] } } } } };
  const page = view(`/studio/week/${moduleId}/slot%3AM1%3A2`);
  const essentials = screen.getByRole('region', { name: 'Week Essentials' });
  const overview = screen.getByRole('region', { name: 'Week Overview Video' });
  const liveSection = screen.getByRole('region', { name: 'Weekly live session' });
  expect(within(essentials).getAllByRole('article')).toHaveLength(4);
  expect(screen.queryByText('Live & Week Overview')).toBeNull();
  expect(essentials.compareDocumentPosition(liveSection) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(liveSection.compareDocumentPosition(overview) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(overview.compareDocumentPosition(screen.getByRole('navigation', { name: 'Points this week' })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  for (const resource of resources) {
    expect(page.container.querySelectorAll(`[data-component-id="${resource.id}"]`)).toHaveLength(1);
    const tile = page.container.querySelector(`[data-component-id="${resource.id}"]`)! as HTMLElement;
    const button = within(tile).getAllByRole('button')[0];
    if (contentAvailable) {
      fireEvent.click(button);
      expect(await screen.findByRole('region', { name: 'Canonical activity' })).toHaveTextContent(resource.id);
      expect(screen.getByTestId('location')).toHaveTextContent(`?activity=${resource.id}`);
      fireEvent.click(screen.getByRole('button', { name: 'Back to Week' }));
    } else expect(button).toBeDisabled();
  }
  expect(JSON.stringify(assigned)).toBe(original);
});
it('waits for authored grouping before redirecting an old reading deep link', async () => {
  const current = state(); mocks.state = { ...current, points: { ...current.points, data: null, loading: true } };
  const page = view('/studio/week/M1/slot%3AM1%3A2/point/P1?tab=reading');
  expect(screen.getByTestId('location')).toHaveTextContent('?tab=reading');
  mocks.state = current;
  await act(async () => page.rerender(<MemoryRouter><Location /><Routes><Route path="/studio/week/:moduleId/:weekId/point/:pointId" element={<StudioWeeklyPage />} /><Route path="/studio/week/:moduleId/:weekId" element={<StudioWeeklyPage />} /></Routes></MemoryRouter>));
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('?activity=R1'));
});
it('shows a retry rather than an indefinite loader for an unavailable week', () => {
  const current = state(); mocks.state = { ...current, weekly: { ...current.weekly, real: null } }; view();
  expect(screen.getByRole('alert')).toHaveTextContent('could not be loaded');
  fireEvent.click(screen.getByRole('button', { name: 'Retry week' })); expect(current.weekly.refresh).toHaveBeenCalledOnce();
});
it('converts real duration units and rejects another module with a matching slot number', () => {
  expect(referenceActivity({ ...activity, isQuiz: true, quizDuration: 90, quizTimeUnit: 'seconds' }).minutes).toBe(1.5);
  expect(referenceActivity({ ...activity, expectedHours: null }).minutes).toBeNull();
  expect(weekMatches(plan.weeks[0], 'M2', 'slot:M2:2')).toBe(false);
});

it('moves explicitly assigned narration into the Reading Room and retains the weekly podcast', async () => {
  const current = state();
  const activities = [...plan.selectedWeek!.activities,
    { ...activity, id: 'N1', title: 'Narrated section', type: 'podcast', sourceContentType: 'point_narrated', sourceReadingComponentIds: ['R1'] },
    { ...activity, id: 'WP', title: 'Weekly podcast', type: 'podcast', sourceContentType: 'podcast' }];
  current.points.data.weeks.W2.points[0].componentIds.push('N1');
  mocks.state = { ...current, weekly: { ...current.weekly, real: { ...plan, selectedWeek: { ...plan.selectedWeek, activities } } } };
  const page = view();
  expect(screen.queryByText('Audio & narrated lessons')).toBeNull();
  expect(page.container.querySelector('[data-component-id="N1"]')).toBeNull();
  expect(screen.getByText('Weekly podcast')).toBeVisible();
  expect(screen.queryByText(/assigned audio sections? in the Reading Room/)).toBeNull();
  expect(screen.queryByRole('button', { name: 'Open Reading Room' })).toBeNull();
  fireEvent.click(page.container.querySelector('[data-component-id="R1"] button')!);
  expect(await screen.findByRole('region', { name: 'Canonical activity' })).toHaveTextContent('R1');
  expect(page.container.querySelector('[data-reference-week]')).toBeNull();
});

it.each(['commercial', 'apprenticeship'])('defers the hidden week poster on direct reading entry and restores it on return (%s)', async kind => {
  const current = state();
  const poster = { ...activity, id: 'POSTER', title: 'Week poster', sourceContentType: 'poster',
    studio: { poster: { url: 'https://example.test/week.pdf', version: 'v1' } } };
  const assigned = { ...plan, selectedWeek: { ...plan.selectedWeek!, activities: [...plan.selectedWeek!.activities, poster] } };
  const original = JSON.stringify(assigned);
  mocks.state = { ...current, identity: { kind, id: '42' }, weekly: { ...current.weekly, real: assigned },
    points: { ...current.points, data: null, loading: true } };
  const page = view('/studio/week/M1/slot%3AM1%3A2?activity=R1');
  expect(screen.getByRole('region', { name: 'Canonical activity' })).toHaveTextContent('R1');
  expect(page.container.querySelector('[data-reference-week]')).toBeNull();
  expect(posterPreview).not.toHaveBeenCalled();
  expect(mocks.details).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Back to Week' }));
  expect(await screen.findByRole('img', { name: 'Week poster' })).toBeVisible();
  expect(posterPreview).toHaveBeenCalledTimes(1);
  expect(page.container.querySelector('[data-reference-week]')).toBeVisible();
  expect(JSON.stringify(assigned)).toBe(original);
  fireEvent.click(page.container.querySelector('[data-component-id="R1"] button')!);
  expect(page.container.querySelector('[data-reference-week]')).toBeNull();
  expect(posterPreview).toHaveBeenCalledTimes(1);
});

it.each(['?activity=G', '?resource=G', '/point/P1?tab=reading&activity=G', '/activity/G', '/point/P1/activity/G'])('blocks navigation-only deep links (%s) without mounting timing or completion engines', async suffix => {
  const current = state();
  const guide = { ...activity, id: 'G', title: 'Week 11 | 00 - Week overview', studio: { navigationOnly: true } };
  mocks.state = { ...current, weekly: { ...current.weekly, real: { ...plan, selectedWeek: { ...plan.selectedWeek, activities: [guide, ...plan.selectedWeek!.activities] } } } };
  mocks.details.mockResolvedValue({ components: [{ componentId: 'G', moduleId: 'M1', weekId: 'W2', contentHtml: '<p>Authored week guidance.</p>' }] });
  const page = view(`/studio/week/M1/slot%3AM1%3A2${suffix}`);
  expect(await screen.findByText('Authored week guidance.')).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent('This is navigation guidance');
  expect(page.container.querySelector('[data-component-id="G"]')).toBeNull();
  expect(screen.queryByRole('heading', { name: guide.title })).toBeNull();
  expect(screen.getByText('1 of 4 required learning activities · 1 Learning Points')).toBeVisible();
  expect(screen.getAllByText('25%').length).toBeGreaterThan(0);
  expect(mocks.mounted).not.toHaveBeenCalled();
});
