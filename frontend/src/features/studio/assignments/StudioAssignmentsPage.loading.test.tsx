import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { invalidateLearnerReads } from '@/api/learnerRead';
import { StudioCoachingProvider } from '../coaching/StudioCoachingProvider';
import { StudioRemindersProvider } from '../reminders/StudioRemindersProvider';
import StudioAssignmentsPage from './StudioAssignmentsPage';
vi.mock('@/features/learning-view/StudioEligibilityContext', () => ({ useStudioModuleId: () => 'M1' }));

// The transport is entirely synthetic. Real page hooks, providers, grouping,
// details and history run; no learner, database or external service is touched.
const auth = vi.hoisted(() => ({ account: { id: 1, role: 'learner', subjectType: 'learner', subjectId: 125, learnerType: 'commercial' } }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth }) }));
// Direct assignment entry has no previously selected week in the Studio shell.
vi.mock('../lovable/context', () => ({ useReferenceStudio: () => ({ weekly: { real: null } }) }));

const requests: string[] = [];
let failedPath = '';
let heldPath = '';
let finishHeld: (() => void) | undefined;
let savedStatus = 'draft';
let wrongLearner = false;
let dateNeedsReview = false;
const row = (componentId: string, sessionDate: string) => ({ componentId, sessionDate, moduleId: 'M1',
  type: 'assignment', component: `Assignment · ${componentId}`, module: 'Module', week: 'Week', expectedOtjh: 2, contentAvailable: true });

beforeEach(() => {
  clearAllCachedResources(); requests.length = 0;
  failedPath = ''; heldPath = ''; finishHeld = undefined; savedStatus = 'draft'; wrongLearner = false; dateNeedsReview = false;
  auth.account = { id: 1, role: 'learner', subjectType: 'learner', subjectId: 125, learnerType: 'commercial' };
  vi.useFakeTimers({ toFake: ['Date'] }); vi.setSystemTime(new Date('2026-12-10T12:00:00Z'));
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost');
    const path = url.pathname + url.search;
    requests.push(path);
    expect(init?.method ?? 'GET').toBe('GET');
    const base = `/learner_api/monthly-submission/${auth.account.learnerType}/${auth.account.subjectId}/`;
    const statuses = `/learner_api/reflection/submissions/?learnerKind=${auth.account.learnerType}&learnerId=${auth.account.subjectId}`;
    let body: unknown;
    if (path === base) body = { learner: { id: String(wrongLearner ? 999 : auth.account.subjectId), name: 'Synthetic learner' },
      components: [row('OLD', '2026-11-01'), row('CURRENT', '2026-11-01'), row('NEXT', '2027-01-01')],
      componentMarkingStatus: {}, componentProgress: [], videoProgress: [] };
    else if (path === `${base}dates/`) body = { activity_dates: {
      CURRENT: { date: '2026-12-07', date_source: 'builder_week', date_needs_review: dateNeedsReview, due_timing: 'end of week', week_end: '2026-12-13' },
    } };
    else if (path === statuses) body = { statuses: [{ activityType: 'assignment', activityId: 'CURRENT', status: savedStatus, submissionCount: savedStatus === 'draft' ? 0 : 1 }] };
    else if (path === `${base}assignments/CURRENT/`) body = { componentId: 'CURRENT', assignmentBrief: 'Explain your campaign decisions.' };
    else if (path === `${statuses}&activityType=assignment&activityId=CURRENT`) body = { submission: { status: savedStatus, submissionAttempts: [
      { number: 1, status: savedStatus, answer: 'Synthetic saved answer', actualTimeHours: '2', coachFeedback: '', submittedAt: '2026-12-08T12:00:00Z' },
    ] } };
    // A forbidden dependency never resolves: rendering must not need it, and
    // the allowlist assertions below also catch background request fan-out.
    else return new Promise<Response>(() => {});
    if (heldPath && new RegExp(heldPath).test(path)) await new Promise<void>(resolve => { finishHeld = resolve; });
    return new Response(JSON.stringify(failedPath && path.includes(failedPath) ? { error: 'Fixture access denied' } : body),
      { status: failedPath && path.includes(failedPath) ? 403 : 200 });
  }));
});
afterEach(() => { cleanup(); clearAllCachedResources(); vi.useRealTimers(); vi.unstubAllGlobals(); });

function Surface() {
  return <StudioCoachingProvider><StudioRemindersProvider><StudioAssignmentsPage /></StudioRemindersProvider></StudioCoachingProvider>;
}
function view(path = '/studio/assignments') {
  return render(<MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/studio/assignments" element={<Surface />} />
    <Route path="/studio/:kind/:learnerId/assignments" element={<Surface />} />
  </Routes></MemoryRouter>);
}

it.each(['commercial', 'apprenticeship'])('renders the canonical current-month draft using only four assignment reads for %s', async kind => {
  auth.account.learnerType = kind;
  view();
  expect(await screen.findByText('Explain your campaign decisions.')).toBeVisible();
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('December 2026');
  expect(screen.getByText('Draft saved')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Continue assignment' })).toHaveAttribute('href', '/studio/assignments/CURRENT?month=2026-12');
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.queryByText('Loading your monthly assignment…')).not.toBeInTheDocument();
  expect(requests.sort()).toEqual([
    `/learner_api/monthly-submission/${kind}/125/`,
    `/learner_api/monthly-submission/${kind}/125/dates/`,
    `/learner_api/monthly-submission/${kind}/125/assignments/CURRENT/`,
    `/learner_api/reflection/submissions/?learnerKind=${kind}&learnerId=125`,
  ].sort());
});

it('renders the brief while the selected submission history is still pending', async () => {
  savedStatus = 'submitted_for_tutor_review'; heldPath = '&activityType=assignment';
  view();
  expect(await screen.findByText('Explain your campaign decisions.')).toBeVisible();
  expect(screen.getByText('Submitted for review')).toBeVisible();
  expect(screen.getByRole('link', { name: 'View submission' })).toBeVisible();
  expect(screen.queryByText('Synthetic saved answer')).toBeNull();
  await waitFor(() => expect(finishHeld).toBeTypeOf('function'));
  await act(async () => { finishHeld?.(); });
  expect(await screen.findByRole('article', { name: 'Submission 1' })).toBeVisible();
  expect(screen.getByText('Synthetic saved answer')).toBeInTheDocument();
  expect(requests).toHaveLength(5);
});

it('renders the assignment and saved-work action independently of a pending brief', async () => {
  heldPath = '/assignments/CURRENT/'; view();
  expect(await screen.findByRole('link', { name: 'Continue assignment' })).toBeVisible();
  expect(screen.getByText('Loading the assignment brief…')).toBeVisible();
  await act(async () => { finishHeld?.(); });
  expect(await screen.findByText('Explain your campaign decisions.')).toBeVisible();
});

it('surfaces an assignment error immediately even if dates are pending, and retries', async () => {
  failedPath = '/monthly-submission/commercial/125/'; heldPath = '/dates/'; view();
  expect(await screen.findByRole('alert')).toHaveTextContent('Fixture access denied');
  expect(screen.queryByRole('link', { name: 'Continue assignment' })).toBeNull();
  failedPath = ''; heldPath = '';
  await act(async () => { finishHeld?.(); });
  fireEvent.click(screen.getByRole('button', { name: 'Retry assignment' }));
  expect(await screen.findByText('Explain your campaign decisions.')).toBeVisible();
});

it('preserves the existing 45-second deadline and exposes the actual assignment-list timeout', async () => {
  vi.useFakeTimers();
  // Only the list stalls; successful statuses do not establish that the
  // assignment list loaded. The literal reported error originates here.
  heldPath = '^/learner_api/monthly-submission/commercial/125/$';
  view();
  await act(async () => { await vi.advanceTimersByTimeAsync(45_000); });
  expect(screen.getByRole('alert')).toHaveTextContent('Loading is taking longer than expected. Please try again.');
  expect(screen.queryByRole('link', { name: 'Continue assignment' })).toBeNull();
  await act(async () => { finishHeld?.(); });
});

it('preserves the 30-second date deadline without waiting for an unrelated source', async () => {
  vi.useFakeTimers(); heldPath = '/dates/'; view();
  await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
  expect(screen.getByRole('alert')).toHaveTextContent('Assignment dates could not be loaded. Please try again.');
  expect(screen.queryByRole('link', { name: 'Continue assignment' })).toBeNull();
  await act(async () => { finishHeld?.(); });
});

it.each(['/dates/', '/reflection/submissions/'])('fails closed and retries a required read: %s', async path => {
  failedPath = path; view();
  expect(await screen.findByRole('alert')).toHaveTextContent('Fixture access denied');
  expect(screen.queryByRole('link', { name: 'Continue assignment' })).toBeNull();
  failedPath = ''; fireEvent.click(screen.getByRole('button', { name: 'Retry assignment' }));
  expect(await screen.findByText('Explain your campaign decisions.')).toBeVisible();
});

it('does not substitute a guessed month when the canonical date needs review', async () => {
  dateNeedsReview = true; view();
  expect(await screen.findByText('No assignment is available for your current reporting month.')).toBeVisible();
  expect(requests.some(path => path.includes('/assignments/CURRENT/'))).toBe(false);
});

it('does not display assignment content returned for another learner', async () => {
  wrongLearner = true; view();
  expect(await screen.findByRole('alert')).toHaveTextContent('different learner');
  expect(screen.queryByRole('link', { name: 'Continue assignment' })).toBeNull();
});

it('keeps staff previews read-only with the same scoped requests', async () => {
  auth.account.role = 'staff'; view('/studio/commercial/125/assignments');
  expect(await screen.findByText('Explain your campaign decisions.')).toBeVisible();
  expect(screen.getByText('Read-only learner preview')).toBeVisible();
  expect(screen.queryByRole('link', { name: 'Continue assignment' })).toBeNull();
  expect(requests).toHaveLength(4);
});

it('refreshes saved status after canonical submission invalidation', async () => {
  view(); await screen.findByText('Explain your campaign decisions.');
  savedStatus = 'submitted_for_tutor_review';
  act(() => invalidateLearnerReads());
  expect(await screen.findByRole('link', { name: 'View submission' })).toBeVisible();
  expect(await screen.findByRole('article', { name: 'Submission 1' })).toBeVisible();
  expect(requests.some(path => /training-plan|lectures|monthly\/plan|metrics|overview-week|calendar|review-sessions/.test(path))).toBe(false);
});
