import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { clearAllCachedResources } from '@/api/cachedRequest';
import Page from './StudioLearningRecordPage';
vi.mock('@/features/learning-view/StudioEligibilityContext', () => ({ useStudioModuleId: () => 'M1' }));

const auth = vi.hoisted(() => ({ account: { id: 1, role: 'learner', subjectId: 125, learnerType: 'commercial' } as Record<string, unknown> }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth }) }));
const calls: string[] = [];
let empty = false, denied = false;
const detail = {
  id: '125', modules: ['Social Media'], components: [
    { componentId: 'READ', component: 'Recorded reading', module: 'Social Media', moduleId: 'M1', weekId: 'W2', week: 'Week 2', type: 'reading', contentHtml: '<p>Reading</p>' },
    { componentId: 'QUIZ', component: 'Recorded quiz', module: 'Social Media', moduleId: 'M1', weekId: 'W2', week: 'Week 2', type: 'quiz', isQuiz: true, quizMeta: { quizId: 17 } },
    { componentId: 'OTHER', component: 'Other week result', module: 'Social Media', moduleId: 'M1', weekId: 'W1', week: 'Week 1', type: 'reading' },
  ], componentProgress: [{ componentId: 'OTHER', passed: true }, { componentId: 'READ', passed: true, submittedAt: '2026-12-01T12:00:00Z' }], videoProgress: [],
  quizAttempts: [{ componentId: 'QUIZ', quizId: 17, attempt: 1, grade: .625, passed: false, submittedAt: '2026-12-01T13:00:00Z' }],
};
beforeEach(() => {
  clearAllCachedResources(); calls.length = 0; empty = false; denied = false;
  auth.account = { id: 1, role: 'learner', subjectId: 125, learnerType: 'commercial' };
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost'); calls.push(url.pathname + url.search);
    expect(init?.method ?? 'GET').toBe('GET');
    if (denied || url.pathname.includes('/126/')) return new Response(JSON.stringify({ error: 'Forbidden learner' }), { status: 403 });
    let body: unknown;
    if (url.pathname.includes('/metrics/')) body = { programme: { completed: 1, total: 2, percent: 50, status: 'ready' }, ksb: { completed: 1, total: 3, percent: 33, status: 'ready' }, otjh: { actual: 12.25, planned: 100 } };
    else if (url.pathname.endsWith('/my-learning/commercial/125/')) body = { learner: { id: '125', kind: 'commercial', programme: 'Marketing Executive' }, modules: empty ? [] : [{ id: 'current:M1', title: 'Social Media', source: 'current', completedActivityCount: 1, activityCount: 2 }], summary: { current: {}, previous: {} }, upcoming: [], otjh: {} };
    else if (url.pathname.includes('/modules/current%3AM1/')) body = { subjectId: 'current:M1', detail, activity: null, metadata: { covers: {}, current_subjects: [{ id: 'M1', title: 'Social Media' }] }, schedule: {}, sessions: [] };
    else if (url.pathname.includes('/reflection/submissions/')) body = url.searchParams.has('activityId') ? { submission: { status: 'submitted_for_tutor_review', submittedAt: '2026-12-01T12:00:00Z', learningReflection: 'I matched the channel to the audience.', ksbCodes: [], ksbExplanations: {}, selectedBenefits: [], evidenceFiles: [], actualTimeHours: '0.1' } } : { statuses: [{ activityType: 'reading', activityId: 'READ', status: 'submitted_for_tutor_review' }] };
    else if (url.pathname.includes('/studio/') && url.pathname.endsWith('/home/')) {
      const first = url.searchParams.get('weekId') === 'slot:M1:1';
      body = { modules: empty ? [] : [{ id: 'M1', title: 'Social Media' }], weeks: empty ? [] : [1, 2].map(n => ({ id: `M1:${n}`, moduleId: 'M1', weekId: `W${n}`, slotNumber: n, weekNumber: n, kind: 'live-session', title: `Week ${n}`, startDate: '2026-12-01', endDate: '2026-12-07', status: 'current', progress: 50, completedActivities: 1, totalActivities: 2, attendance: 'upcoming', sessionState: 'upcoming', holidayNote: '', holidays: [] })),
        selectedWeek: empty ? null : { weekId: `M1:${first ? 1 : 2}`, summary: { ksbCount: 1, achievedKsbCount: 1, otjhHours: first ? 2 : 0.25, plannedOtjhHours: 1, untimedActivities: 0 }, liveSession: null,
          activities: (first ? ['OTHER'] : ['READ', 'QUIZ']).map(id => ({ id, title: id === 'OTHER' ? 'Other week result' : id === 'READ' ? 'Recorded reading' : 'Recorded quiz', type: id === 'QUIZ' ? 'quiz' : 'reading', isQuiz: id === 'QUIZ', contentAvailable: true, quizId: id === 'QUIZ' ? 17 : null, status: id === 'QUIZ' ? 'not-started' : 'completed', expectedHours: 0.5, actualHours: id === 'QUIZ' ? 0 : first ? 2 : 0.25, durationMinutes: null, quizDuration: null, quizTimeUnit: null, ksbCodes: [first ? 'K2' : 'K1'] })) } };
    }
    else if (url.pathname.includes('/weekly/plan/')) body = { modules: [{ id: 'M1', title: 'Social Media' }], weeks: [{ id: 'M1:2', moduleId: 'M1', weekId: 'W2', slotNumber: 2, weekNumber: 2, kind: 'live-session', title: 'Week 2', startDate: '2026-12-01', endDate: '2026-12-07', status: 'current', progress: 50, completedActivities: 1, totalActivities: 2, attendance: 'upcoming', sessionState: 'upcoming', holidayNote: '', holidays: [] }], selectedWeek: null };
    else if (url.pathname.includes('/certificates/')) body = url.pathname.endsWith('/template/') ? { template: { id: 1, version: 1, title: 'Certificate', minimumProgress: 80 }, csrfToken: 'synthetic-csrf' } : { configured: true, certificate: null, eligibility: { eligible: false, missing: ['Complete all required activities in the selected week Points.'] } };

    else throw new Error(`Unapproved request: ${url.pathname}`);
    return new Response(JSON.stringify(body));
  }));
});
afterEach(() => { cleanup(); clearAllCachedResources(); vi.unstubAllGlobals(); window.history.replaceState({}, '', '/'); });
function Location() { return <p>{useLocation().pathname}</p>; }
function view(path = '/studio/learning-record') {
  window.history.replaceState({}, '', path);
  return render(<MemoryRouter initialEntries={[path]}><Routes><Route path="/studio/learning-record" element={<Page />} /><Route path="/studio/:kind/:learnerId/learning-record" element={<Page />} /><Route path="*" element={<Location />} /></Routes></MemoryRouter>);
}
it('keeps the canonical reader responsible for an explicitly selected module', async () => {
  view('/studio/learning-record?module=M2');
  await screen.findByText('Recorded reading');
  expect(calls.some(path => path.includes('moduleId=M2'))).toBe(true);
  expect(calls.every(path => path.includes('/commercial/125/') || path.includes('learnerId=125'))).toBe(true);
});
it('uses weekly totals, failed quiz attempts and lazily reads saved reflections without issuing or timing', async () => {
  view();
  await screen.findByText('Recorded reading');
  expect(screen.getByText('1 of 2 activities complete')).toBeVisible();
  expect(screen.getByText('0.25 h')).toBeVisible();
  expect(screen.queryByText('12.25 h')).not.toBeInTheDocument();
  expect(screen.queryByText('Other week result')).not.toBeInTheDocument();
  expect(screen.getByText(/Attempt 1: 63% · Not passed/)).toBeVisible();
  expect(calls.filter(path => path.includes('activityId='))).toHaveLength(0);
  fireEvent.click(await screen.findByRole('button', { name: 'View saved reflection' }));
  expect(await screen.findByText('I matched the channel to the audience.')).toBeVisible();
  expect(calls.find(path => path.includes('activityId=READ'))).toContain('activityType=reading');
  expect(calls.some(path => /time-tracking|certificates/.test(path))).toBe(false);
});
it('resolves the scheduled Studio week only when reviewing an activity', async () => {
  view(); await screen.findByText('Recorded reading');
  expect(calls.some(path => path.includes('/weekly/'))).toBe(false);
  fireEvent.click(screen.getAllByRole('button', { name: 'Review activity' })[0]);
  expect(await screen.findByText('/studio/week/M1/slot%3AM1%3A2/activity/READ')).toBeVisible();
});
it('shows genuine empty records and does not fetch module details', async () => {
  empty = true; view(); await screen.findByText('No learning records are available yet.');
  expect(calls.some(path => path.includes('/modules/'))).toBe(false);
});
it('hides prior records immediately on account switch and surfaces access denial', async () => {
  const rendered = view(); await screen.findByText('Recorded reading');
  auth.account = { ...auth.account, id: 2, subjectId: 126 };
  rendered.rerender(<MemoryRouter><Page /></MemoryRouter>);
  expect(screen.queryByText('Recorded reading')).not.toBeInTheDocument();
  await waitFor(() => expect(screen.getAllByRole('alert').length).toBeGreaterThan(0));
  expect(screen.queryByText('I matched the channel to the audience.')).not.toBeInTheDocument();
});
it.each(['admin', 'staff'])('keeps %s preview identity explicit and all reads scoped', async role => {
  auth.account = { id: 9, role }; view('/studio/commercial/125/learning-record');
  await screen.findByText('Recorded reading');
  expect(screen.getByText('Read-only learner preview')).toBeVisible();
  fireEvent.click(screen.getAllByRole('button', { name: 'Review activity' })[0]);
  expect(await screen.findByText('/studio/commercial/125/week/M1/slot%3AM1%3A2/activity/READ')).toBeVisible();
});
it('shows a forbidden response without fabricated empty success', async () => {
  denied = true; view(); await waitFor(() => expect(screen.getAllByRole('alert').length).toBeGreaterThan(0));
  expect(screen.queryByText('No learning records are available yet.')).not.toBeInTheDocument();
});

it('keeps every section scoped to the selected week and preserves that selection across tabs', async () => {
  view(); await screen.findByText('Recorded reading');
  fireEvent.change(screen.getByLabelText('Week'), { target: { value: 'slot:M1:1' } });
  await screen.findByText('Other week result');
  expect(screen.queryByText('Recorded reading')).not.toBeInTheDocument();
  expect(screen.getByText('2 h')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'KSB evidence' }));
  expect(await screen.findByText('K2')).toBeVisible();
  expect(screen.queryByText('K1')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Accepted hours' }));
  expect(await screen.findByText('Other week result')).toBeVisible();
  expect(screen.queryByText('Recorded quiz')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Certificates' }));
  await screen.findByText('No certificate has been issued');
  expect(calls.some(path => path.includes('/modules/week%3AM1%3AW1/'))).toBe(true);
  expect(screen.queryByText('Programme certificate')).not.toBeInTheDocument();
  expect(screen.getByLabelText('Week')).toHaveValue('slot:M1:1');
  expect(calls.some(path => /metrics|overview/.test(path))).toBe(false);
});
