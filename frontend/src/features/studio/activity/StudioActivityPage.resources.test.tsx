import type { ReactNode } from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { invalidateLearnerReads, readLearnerJson } from '@/api/learnerRead';
import type { WeeklyLearningResponse } from '@/api/weeklyLearning';
import reviewed from '../week/reviewedWeeklyResources.json';
import StudioActivityPage from './StudioActivityPage';

const moduleId = 'MOD-20260916132543446957B40D238B7516';
const physicalWeek = 'WEEK-20260916132544534611EDW';
const rows = reviewed.filter(row => row.moduleId === moduleId && row.weekId === physicalWeek);
const slot = `slot:${moduleId}:13`;
const ids = Object.fromEntries(rows.map(row => [row.role, row.componentId]));
const points = { weeks: { [physicalWeek]: { moduleId, points: [{ id: rows[0].overviewGroupId!, title: 'Live & Overview', componentIds: rows.map(row => row.componentId) }] } } };

vi.mock('@/api/learnerRead', async original => ({ ...await original<typeof import('@/api/learnerRead')>(), readLearnerJson: vi.fn() }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { role: 'learner', learnerType: 'commercial', subjectId: 125 } } }) }));
vi.mock('../learning/useStudioPointPlan', () => ({ useStudioPointPlan: () => ({ data: points, loading: false, error: null, refresh: vi.fn() }) }));
vi.mock('../reading/StudioReadingRoom', () => ({ StudioReadingRoom: ({ title, relatedResources }: { title: string; relatedResources?: ReactNode }) => <main><h1>{title}</h1>{relatedResources}</main> }));
vi.mock('../media/StudioMediaRoom', () => ({ StudioMediaRoom: ({ title, relatedResources }: { title: string; relatedResources?: ReactNode }) => <main><h1>{title}</h1>{relatedResources}</main> }));

function payload(): WeeklyLearningResponse {
  return {
    modules: [{ id: moduleId, title: 'Risk Management' }],
    weeks: [{ id: `${moduleId}:13`, moduleId, weekId: physicalWeek, slotNumber: 13, weekNumber: 11, kind: 'live-session', title: 'Week 11', startDate: '', endDate: '', status: 'current', progress: 0, completedActivities: 0, totalActivities: 3, attendance: 'unmarked', sessionState: 'unscheduled', holidayNote: '', holidays: [] }],
    selectedWeek: {
      weekId: `${moduleId}:13`, liveSession: null,
      summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 0, plannedOtjhHours: 0, untimedActivities: 0 },
      // These reviewed legacy resources have no sourceContentType. Their
      // Studio-only material/section evidence is required to classify them.
      activities: rows.map(row => ({ id: row.componentId, title: `${row.role} resource`, type: row.role === 'chapter_reading' ? 'reading' : 'video', isQuiz: false, status: 'not-started', expectedHours: 0, actualHours: 0, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true,
        studio: { sourceMaterialId: row.sourceMaterialId, sourceSectionTitle: row.sourceSectionTitle } })),
    },
  };
}

beforeEach(() => {
  clearAllCachedResources();
  vi.clearAllMocks();
  vi.mocked(readLearnerJson).mockImplementation(async url => {
    if (!url.startsWith('/learner_api/studio/')) throw new Error('Activity must use the Studio projection');
    return payload();
  });
});
afterEach(() => { cleanup(); clearAllCachedResources(); });

function view(role: string) {
  return render(<MemoryRouter initialEntries={[`/studio/week/${moduleId}/${encodeURIComponent(slot)}/activity/${ids[role]}`]}>
    <Routes><Route path="/studio/week/:moduleId/:weekId/activity/:activityId" element={<StudioActivityPage />} /></Routes>
  </MemoryRouter>);
}

it.each(['song', 'podcast', 'chapter_reading'])('renders the reviewed Week 11 companions on a direct %s link using the real Studio read hook', async role => {
  view(role);
  const nav = within(await screen.findByRole('navigation', { name: 'Other resources from this week' }));
  expect(nav.getAllByRole('link')).toHaveLength(2);
  for (const row of rows.filter(row => row.role !== role)) {
    expect(nav.getByRole('link', { name: new RegExp(`${row.role} resource`) })).toHaveAttribute('href', `/studio/week/${moduleId}/${encodeURIComponent(slot)}/activity/${row.componentId}`);
  }
  expect(readLearnerJson).toHaveBeenCalledExactlyOnceWith(`/learner_api/studio/commercial/125/home/?preferCurrent=0&moduleId=${moduleId}&weekId=${encodeURIComponent(slot)}`);
});

it('keeps companions when navigating between reviewed resources and after cache invalidation', async () => {
  view('song');
  fireEvent.click(await screen.findByRole('link', { name: 'Read: chapter_reading resource' }));
  expect(await screen.findByRole('heading', { name: 'chapter_reading resource' })).toBeVisible();
  expect(screen.getByRole('link', { name: 'Play: song resource' })).toBeVisible();
  expect(readLearnerJson).toHaveBeenCalledTimes(1);
  invalidateLearnerReads();
  await waitFor(() => expect(readLearnerJson).toHaveBeenCalledTimes(2));
  expect(await screen.findByRole('link', { name: 'Listen: podcast resource' })).toBeVisible();
});

it('rejects an unrelated selected week even when it contains the same component ID', async () => {
  const wrong = payload();
  wrong.weeks[0] = { ...wrong.weeks[0], id: `${moduleId}:14`, slotNumber: 14 };
  wrong.selectedWeek!.weekId = `${moduleId}:14`;
  vi.mocked(readLearnerJson).mockResolvedValue(wrong);
  view('song');
  expect(await screen.findByRole('heading', { name: 'This assigned activity is not available' })).toBeVisible();
  expect(screen.queryByRole('navigation', { name: 'Other resources from this week' })).not.toBeInTheDocument();
});
