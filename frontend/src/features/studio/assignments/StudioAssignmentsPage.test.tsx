import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { LearnerComponentEntry } from '@/api/learnerDetail';
import type { WeeklyLearningResponse } from '@/api/weeklyLearning';
import { useMonthlySubmission } from '@/pages/learner/monthly-submission/useMonthlySubmission';
import { useStudioAssignmentPlan } from './useStudioAssignmentPlan';
import { useStudioIdentity } from '../learning/useStudioLearning';
import StudioAssignmentsPage from './StudioAssignmentsPage';

const state = vi.hoisted(() => ({ role: 'learner', plan: null as WeeklyLearningResponse | null }));
vi.mock('@/features/learning-view/StudioEligibilityContext', () => ({ useStudioModuleId: () => 'M1' }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { role: state.role, subjectType: 'learner', subjectId: '42' } } }) }));
vi.mock('../learning/useStudioLearning', () => ({ useStudioIdentity: vi.fn() }));
vi.mock('../lovable/context', () => ({ useReferenceStudio: () => ({ weekly: { real: state.plan } }) }));
vi.mock('@/pages/learner/monthly-submission/useMonthlySubmission', () => ({ useMonthlySubmission: vi.fn() }));
vi.mock('./useStudioAssignmentPlan', () => ({ useStudioAssignmentPlan: vi.fn() }));
vi.mock('@/pages/learner/monthly-submission/AssignmentDetailsCard', () => ({ AssignmentDetailsCard: (props: { assignment: { title: string }; navigation: { assignmentHref: string }; readOnly: boolean }) =>
  <div><h2>{props.assignment.title}</h2>{props.readOnly ? <p>Read-only preview</p> : <a href={props.navigation.assignmentHref}>Start assignment</a>}</div> }));
vi.mock('@/pages/learner/video-watch/page', () => ({ default: ({ studio }: { studio: { id: string; componentId: string; readOnly: boolean } }) =>
  <p>Canonical engine: {studio.id}/{studio.componentId}/{String(studio.readOnly)}</p> }));

const row = (id: string, date: string): LearnerComponentEntry => ({ componentId: id, type: 'assignment', component: `Assignment ${id}`, moduleId: 'M1', module: 'Module', week: 'Week', sessionDate: date, expectedOtjh: 2, assignmentBrief: 'Assigned brief' });
function view(path = '/studio/assignments') {
  return render(<MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/studio/assignments" element={<StudioAssignmentsPage />} />
    <Route path="/studio/assignments/:componentId" element={<StudioAssignmentsPage />} />
    <Route path="/studio" element={<p>Current week overview</p>} />
    <Route path="/studio/week/:moduleId/:weekId" element={<p>Selected week overview</p>} />
  </Routes></MemoryRouter>);
}
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date('2026-12-09T12:00:00Z'));
  state.role = 'learner';
  state.plan = null;
  vi.mocked(useStudioIdentity).mockReturnValue({ kind: 'commercial', id: '42' });
  vi.mocked(useMonthlySubmission).mockReturnValue({ real: { id: '42', name: 'Test', components: [row('OLD', '2026-11-01'), row('CURRENT', '2026-12-01'), row('NEXT', '2027-01-01')] }, loading: false, loadError: null, refresh: vi.fn(), includesDetails: false });
  vi.mocked(useStudioAssignmentPlan).mockReturnValue({ metadata: null, statuses: {}, submissionCounts: {}, errors: [], loading: false, retry: vi.fn() });
});
afterEach(() => { cleanup(); vi.useRealTimers(); sessionStorage.clear(); window.history.replaceState({}, '', '/'); });

it('opens the current assigned month, ignoring old saved Tab View selection and query months', () => {
  sessionStorage.setItem('monthly-assignment-selection:commercial:42', JSON.stringify({ month: '2026-11', assignment: 'OLD' }));
  view('/studio/assignments?month=2026-11');
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('December 2026');
  expect(screen.getByRole('link', { name: 'Start assignment' })).toHaveAttribute('href', '/studio/assignments/CURRENT?month=2026-12');
  expect(screen.queryByText('Assignment OLD')).not.toBeInTheDocument();
});
it('does not fall back to an earlier or future assignment in an empty month', () => {
  vi.setSystemTime(new Date('2027-02-01T12:00:00Z')); view();
  expect(screen.getByText('No assignment is available for your current reporting month.')).toBeVisible();
  expect(screen.queryByRole('link', { name: 'Start assignment' })).toBeNull();
});
it('does not expose a different assigned module through the list or a direct assignment link', () => {
  const result = vi.mocked(useMonthlySubmission).getMockImplementation()?.('commercial', '42');
  if (!result?.real) throw new Error('Missing assignment fixture');
  vi.mocked(useMonthlySubmission).mockReturnValue({ ...result, real: { ...result.real,
    components: [row('CURRENT', '2026-12-01'), { ...row('OTHER', '2026-12-01'), moduleId: 'M2' }] } });
  view('/studio/assignments/OTHER');
  expect(screen.getByText('This assignment is not available in your current reporting month.')).toBeVisible();
  expect(screen.queryByText(/Canonical engine/)).toBeNull();
});
it.each(['OLD', 'NOT-ASSIGNED'])('rejects direct links outside current assigned membership: %s', id => {
  view(`/studio/assignments/${id}`);
  expect(screen.getByText('This assignment is not available in your current reporting month.')).toBeVisible();
});
it('keeps a direct assignment refresh in the canonical engine with authenticated identity', async () => {
  view('/studio/assignments/CURRENT');
  expect(await screen.findByText('Canonical engine: 42/CURRENT/false')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Back to assignment brief' })).toHaveAttribute('href', '/studio/assignments?assignment=CURRENT');
  expect(screen.queryByRole('link', { name: 'Back to Week' })).toBeNull();
});
it('does not expose submission actions in staff preview', () => {
  state.role = 'staff'; view(); expect(screen.getByText('Read-only preview')).toBeVisible();
});
it('fails closed when canonical assignment dates fail and offers retry', () => {
  const retry = vi.fn();
  vi.mocked(useStudioAssignmentPlan).mockReturnValue({ metadata: null, statuses: null, submissionCounts: {}, errors: ['Assignment dates could not be loaded.'], loading: false, retry });
  view(); fireEvent.click(screen.getByRole('button', { name: 'Retry assignment' })); expect(retry).toHaveBeenCalledOnce();
  expect(screen.queryByRole('link', { name: 'Start assignment' })).toBeNull();
});
it('denies an unresolved learner identity', () => {
  vi.mocked(useStudioIdentity).mockReturnValue(null); view(); expect(screen.getByRole('alert')).toHaveTextContent('could not verify');
});
it('uses the canonical UK reporting-month boundary', () => {
  vi.setSystemTime(new Date('2026-12-01T00:01:00Z')); view();
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('December 2026');
});

it('returns directly opened assignment briefs to the current week without relying on browser history', () => {
  view();
  fireEvent.click(screen.getByRole('link', { name: 'Back to Week' }));
  expect(screen.getByText('Current week overview')).toBeVisible();
});

it('returns to the selected delivery week rather than choosing a different week', () => {
  state.plan = {
    modules: [{ id: 'M1', title: 'Module' }],
    weeks: [{ id: 'slot:M1:2', moduleId: 'M1', weekId: 'W2', slotNumber: 2, weekNumber: 2, kind: 'live-session', title: 'Selected week', startDate: '2026-12-07', endDate: '2026-12-13', status: 'current', progress: 0, completedActivities: 0, totalActivities: 1, attendance: 'unmarked', sessionState: 'unmarked', holidayNote: '', holidays: [] }],
    selectedWeek: { weekId: 'slot:M1:2', summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 0, plannedOtjhHours: 2, untimedActivities: 0 }, liveSession: null, activities: [] },
  };
  view();
  expect(screen.getByRole('link', { name: 'Back to Week' })).toHaveAttribute('href', '/studio/week/M1/slot%3AM1%3A2');
  fireEvent.click(screen.getByRole('link', { name: 'Back to Week' }));
  expect(screen.getByText('Selected week overview')).toBeVisible();
});

it('keeps a staff preview in the same learner scope when returning to the week', () => {
  state.role = 'staff';
  window.history.replaceState({}, '', '/studio/commercial/42/assignments');
  view();
  expect(screen.getByRole('link', { name: 'Back to Week' })).toHaveAttribute('href', '/studio/commercial/42');
});
