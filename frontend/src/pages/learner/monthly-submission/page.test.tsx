import type { ReactNode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import type { LearnerComponentEntry, LearnerDetail } from '@/api/learnerDetail';
import type { ExtraActivity } from '@/api/extraActivities';
import type { SubmissionAttempt } from '@/api/assignmentAttempts';
import type { HistoricalAssignment } from './useHistoricalAssignments';
import type { CoverMetadata } from '../my-learning/SubjectWorkspace';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { useMonthlySubmission } from './useMonthlySubmission';
import { useResolvedLearner } from '@/hooks/useMyLearner';
import { useLearnerDetailParam } from '@/hooks/useLearnerDetailParam';
import MonthlySubmissionPage from './page';
import { assignmentToday, defaultAssignmentMonth, groupMonthlyAssignments, isOverdueAssignment, trainingPlanAssignments } from './model';

vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <>{children}</> }));
vi.mock('@/hooks/useMyLearner', () => ({ useResolvedLearner: vi.fn() }));
vi.mock('@/hooks/useLearnerDetailParam', () => ({ useLearnerDetailParam: vi.fn() }));
// The list read is driven per test; the selected-assignment read runs for real against fetch.
vi.mock('./useMonthlySubmission', async importOriginal => ({ ...await importOriginal<typeof import('./useMonthlySubmission')>(), useMonthlySubmission: vi.fn() }));
vi.mock('../video-watch/page', () => ({ InlineAttachmentPreview: ({ url }: { url: string }) => <div data-testid="attachment-preview" data-url={url}>Document preview</div> }));

const component = (id: string, extra: Partial<LearnerComponentEntry> = {}): LearnerComponentEntry => ({
  componentId: id, component: 'Assignment 22', type: 'assignment', moduleId: 'M1', module: 'Martech',
  week: 'Data and insight', expectedOtjh: 7, assignmentBrief: 'Explain how data informs your marketing decisions.', ...extra,
});
const real = { id: '125', name: 'Learner', components: [component('A1'), component('A2', { week: 'Digital analytics', assignmentBrief: 'Evaluate the analytics tools.' }),
  component('A3', { component: 'Next assignment' }), component('A4', { component: 'Undated assignment', assignmentBrief: null }),
  component('A1'), component('R1', { type: 'reading' })], componentProgress: [], videoProgress: [], quizAttempts: [] } as unknown as LearnerDetail;
const metadata = { covers: {}, activity_dates: {
  A1: { date: '2026-09-09', month: '2026-09', date_source: 'builder_week' },
  A2: { date: '2026-09-16', month: '2026-09', date_source: 'builder_week' },
  A3: { date: '2026-10-07', month: '2026-10', date_source: 'builder_week' },
  A4: { date: '2026-08-01', month: '2026-08', date_source: 'original_created_at' },
} };
const contract = { months: { '2026-09': { label: 'Month 4 — Martech', topics: ['Data, Insight and Analytics'], planned: 42, source: 'contract' },
  '2026-10': { label: '', topics: ['Marketing strategy'], planned: 30, source: 'contract' } }, contractStatus: 'ready' };

function mockRequests(options: { failed?: 'dates' | 'statuses' | 'contract' | 'history' | 'extras' | 'previous'; previous?: HistoricalAssignment[]; statuses?: Record<string, string>; counts?: Record<string, number>; attempts?: Record<string, SubmissionAttempt[]>; extras?: ExtraActivity[]; dates?: CoverMetadata; contract?: unknown } = {}) {
  const fetcher = vi.fn(async (url: string) => {
    const detail = url.match(/\/monthly-submission\/[^/]+\/[^/]+\/assignments\/([^/]+)\//);
    if (detail) {
      // Serve the brief of the row the page is showing, as the detail endpoint does.
      const id = decodeURIComponent(detail[1]);
      const shown = vi.mocked(useMonthlySubmission).mock.results.at(-1)?.value?.real;
      const row = shown?.components.find(item => item.componentId === id);
      const fields = ['assignmentTopics', 'assignmentBrief', 'assignmentBriefHtml', 'description', 'resourceUrl',
        'fileName', 'downloadAllowed', 'files', 'ksbMappings'] as const;
      return { ok: Boolean(row), json: async () => row
        ? { componentId: id, ...Object.fromEntries(fields.filter(key => row[key] != null).map(key => [key, row[key]])) }
        : { error: "Activity not found in this learner's plan." } };
    }
    if (url.includes('/reflection/extra-activities/')) return { ok: options.failed !== 'extras', json: async () => ({ activities: options.extras || [] }) };
    if (url.includes('/reflection/submissions/') && new URL(url, 'http://localhost').searchParams.get('view') === 'assignments') {
      return { ok: options.failed !== 'previous', json: async () => ({ assignments: options.previous || [] }) };
    }
    const activityId = new URL(url, 'http://localhost').searchParams.get('activityId');
    if (url.includes('/reflection/submissions/') && activityId) return { ok: options.failed !== 'history', json: async () => ({ submission: { submissionAttempts: options.attempts?.[activityId] || [] } }) };
    // The learner page reads its scoped dates endpoint; subject-covers stays for other screens.
    const source = /\/monthly-submission\/[^/]+\/[^/]+\/dates\//.test(url) ? 'dates' : url.includes('/subject-covers/') ? 'covers'
      : url.includes('/training-plan-dashboard/') ? 'contract' : 'statuses';
    const data = source === 'dates' ? { activity_dates: (options.dates || metadata).activity_dates }
      : source === 'covers' ? options.dates || metadata : source === 'contract' ? options.contract || contract : { statuses: [
      { activityType: 'assignment', activityId: 'A1', status: options.statuses?.A1 || 'draft', submissionCount: options.counts?.A1 },
      { activityType: 'assignment', activityId: 'A2', status: options.statuses?.A2 || 'submitted_for_tutor_review', submissionCount: options.counts?.A2 },
      ...Object.entries(options.statuses || {}).filter(([id]) => id !== 'A1' && id !== 'A2')
        .map(([activityId, status]) => ({ activityType: 'assignment', activityId, status, submissionCount: options.counts?.[activityId] })),
    ] };
    return { ok: options.failed !== source, json: async () => options.failed === source ? { error: 'Unavailable' } : data };
  });
  vi.stubGlobal('fetch', fetcher);
  return fetcher;
}
function mount(search = '?month=2026-09') {
  return render(<MemoryRouter initialEntries={['/learner/monthly-submission' + search]}><MonthlySubmissionPage /></MemoryRouter>);
}

function SelectionAddress() {
  const location = useLocation();
  const navigate = useNavigate();
  return <><output aria-label="Submission address">{location.search}</output>
    <button type="button" onClick={() => navigate(-1)}>Previous selection</button>
    <button type="button" onClick={() => navigate(1)}>Next selection</button></>;
}

beforeEach(() => {
  sessionStorage.clear();
  vi.mocked(useResolvedLearner).mockReturnValue({ kind: 'commercial', id: '125' });
  vi.mocked(useMonthlySubmission).mockReturnValue({ real, loading: false, loadError: null, includesDetails: false, refresh: vi.fn() });
  mockRequests();
});
afterEach(() => { cleanup(); clearAllCachedResources(); vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); });

const uploadedExtra: ExtraActivity = { activityId: 'extra:pending', title: 'Independent workshop',
  status: 'submitted_for_tutor_review', month: '2026-09', submittedAt: '2026-10-23T13:00:00Z',
  answer: 'Workshop evidence and learning', reflection: '', ksbs: ['K1'], hours: '1.25',
  coachFeedback: null, reviewedBy: null, reviewedAt: null };

const historical = (evidenceId: number, month: string | null, extra: Partial<HistoricalAssignment> = {}): HistoricalAssignment => ({
  id: `aptem:92:evidence:${evidenceId}`, activityId: `aptem:92:evidence:${evidenceId}`,
  title: `Original assignment ${evidenceId}.pdf`, moduleTitle: 'Original programme module', status: 'accepted',
  month, dateCompleted: month ? `${month}-15` : null, submittedAt: month ? `${month}-16T12:00:00Z` : null,
  submissionOrigin: 'imported_legacy', ...extra,
});

it.each(['commercial', 'apprenticeship'] as const)('includes all historical months and opens the source files and feedback for %s learners', async kind => {
  vi.mocked(useResolvedLearner).mockReturnValue({ kind, id: '125' });
  const previous = Array.from({ length: 7 }, (_, index) => historical(index + 1, `2026-0${index + 1}`));
  const fetcher = mockRequests({ previous: [...previous, previous[0]] });
  mount('?month=2026-01');
  const card = await screen.findByRole('button', { name: /Original assignment 1.pdf/ });
  expect(card).toHaveAttribute('aria-pressed', 'true');
  const selector = screen.getByRole('combobox', { name: 'Choose month' });
  for (let month = 1; month <= 7; month++) expect(within(selector).getAllByRole('option').some(option =>
    (option as HTMLOptionElement).value === `2026-0${month}`)).toBe(true);
  expect(screen.getByText('1 previous Aptem submission')).toBeVisible();
  expect(screen.getAllByRole('button', { name: /Original assignment 1.pdf/ })).toHaveLength(1);
  const details = within(screen.getByRole('region', { name: 'Previous assignment details' }));
  expect(details.getByText('Accepted')).toBeVisible();
  const open = details.getByRole('link', { name: 'View submission and feedback' });
  expect(open).toHaveAttribute('href', `/learner/historical-assignment/${kind}/125/aptem%3A92%3Aevidence%3A1?from=monthly&month=2026-01`);
  expect(details.queryByText(/Start assignment|Revise assignment|OTJ hours/)).toBeNull();
  expect(fetcher.mock.calls.some(([url]) => url.includes(`learnerKind=${kind}&learnerId=125&view=assignments`))).toBe(true);
  expect(fetcher.mock.calls.some(([url]) => /\/assignments\/aptem/.test(url))).toBe(false);
  fireEvent.change(selector, { target: { value: '2026-07' } });
  expect(await screen.findByRole('button', { name: /Original assignment 7.pdf/ })).toBeVisible();
  expect(screen.queryByRole('button', { name: /Original assignment 1.pdf/ })).toBeNull();
});

it('keeps native, historical and extra selections distinct in the same month and preserves original review states', async () => {
  mockRequests({ previous: [historical(1, '2026-09', { status: 'referred' }),
    historical(2, '2026-09', { status: 'pendingassessment' }), historical(3, '2026-09', { status: 'tutorfeedbackreceived' }),
    historical(4, '2026-09', { activityId: 'A1', submissionOrigin: 'native' })],
    extras: [{ ...uploadedExtra, status: 'accepted' }] });
  mount();
  const previous = await screen.findByRole('button', { name: /Original assignment 1.pdf/ });
  expect(previous).toHaveAttribute('aria-pressed', 'false');
  expect(screen.queryByRole('button', { name: /Original assignment 4.pdf/ })).toBeNull();
  expect(screen.getByRole('button', { name: /Original assignment 2.pdf/ })).toHaveTextContent('Awaiting assessment');
  expect(screen.getByRole('button', { name: /Original assignment 3.pdf/ })).toHaveTextContent('Feedback received');
  fireEvent.click(previous);
  expect(screen.getByRole('region', { name: 'Previous assignment details' })).toHaveTextContent('Changes requested');
  expect(screen.queryByText('Explain how data informs your marketing decisions.')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /Extra Activity · Independent workshop/ }));
  expect(screen.getByRole('region', { name: 'Extra activity details' })).toBeVisible();
  expect(screen.queryByRole('region', { name: 'Previous assignment details' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Overdue' }));
  expect(screen.queryByRole('button', { name: /Original assignment/ })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'This month' }));
  expect(screen.getByRole('button', { name: /Original assignment 1.pdf/ })).toBeVisible();
});

it('shows previous submissions without a current assignment plan, including undated evidence', async () => {
  vi.mocked(useMonthlySubmission).mockReturnValue({ real: null, loading: false, loadError: 'Current assignments unavailable', includesDetails: false, refresh: vi.fn() });
  mockRequests({ previous: [historical(1, null), historical(2, null, { dateCompleted: '2026-02-14' })] });
  mount('?month=');
  expect(await screen.findByRole('button', { name: /Original assignment 1.pdf/ })).toBeVisible();
  expect(screen.queryByText('No assignments yet')).toBeNull();
  expect(screen.getByRole('alert')).toHaveTextContent('Current assignments unavailable');
  fireEvent.change(screen.getByRole('combobox', { name: 'Choose month' }), { target: { value: '2026-02' } });
  expect(screen.getByRole('button', { name: /Original assignment 2.pdf/ })).toBeVisible();
});

it('reports a failed history read and lets the learner retry without losing their native work', async () => {
  mockRequests({ failed: 'previous' });
  mount();
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not load previous assignments.');
  expect(await screen.findByText('Explain how data informs your marketing decisions.')).toBeVisible();
  mockRequests({ previous: [historical(1, '2026-01')] });
  fireEvent.click(screen.getByRole('button', { name: 'Retry previous assignments' }));
  expect(await screen.findByRole('option', { name: 'January 2026' })).toBeInTheDocument();
  expect(screen.queryByRole('alert')).toBeNull();
});

it.each(['commercial', 'apprenticeship'] as const)('lists uploaded extra activities and their actual review states for %s learners', async kind => {
  vi.mocked(useResolvedLearner).mockReturnValue({ kind, id: '125' });
  const states = ['submitted_for_tutor_review', 'accepted', 'partial', 'rejected', 'referred', 'escalated'] as const;
  mockRequests({ extras: [
    ...states.map(status => ({ ...uploadedExtra, activityId: `extra:${status}`, title: `Workshop ${status}`, status })),
    { ...uploadedExtra, activityId: 'extra:draft', title: 'Unsubmitted draft', status: 'draft' },
    { ...uploadedExtra, activityId: 'extra:other-month', title: 'Other month workshop', month: '2026-10' },
  ] });
  mount();
  const filters = within(await screen.findByRole('group', { name: 'Filter submissions' }));
  fireEvent.click(filters.getByRole('button', { name: 'Extra activities' }));
  expect(filters.getByRole('button', { name: 'Extra activities' })).toHaveAttribute('aria-pressed', 'true');
  const list = within(screen.getByRole('region', { name: /Extra activities for/ }));
  expect(await list.findByText('6 extra activities submitted')).toBeVisible();
  for (const label of ['Submitted for review', 'Accepted', 'Partially accepted', 'Rejected', 'Changes requested', 'Escalated']) {
    expect(list.getByText(label)).toBeVisible();
  }
  expect(list.queryByText(/Unsubmitted draft|Other month workshop|Assignment 22/)).toBeNull();
  fireEvent.click(list.getByRole('button', { name: /Extra Activity · Workshop rejected/ }));
  const detail = within(screen.getByRole('region', { name: 'Extra activity details' }));
  expect(detail.getByText('Rejected')).toBeVisible();
  expect(detail.queryByText('Accepted')).toBeNull();
  expect(detail.getByText('1.25 hours')).toBeVisible();
  expect(filters.getByRole('button', { name: 'Extra activities' })).toHaveAttribute('aria-pressed', 'true');
});

it('keeps the Extra activities tab selected across months with only pending uploads', async () => {
  vi.mocked(useMonthlySubmission).mockReturnValue({ real: { ...real, components: [] }, loading: false, loadError: null, includesDetails: false, refresh: vi.fn() });
  mockRequests({ extras: [uploadedExtra, { ...uploadedExtra, activityId: 'extra:later', title: 'Later workshop', month: '2026-11' }] });
  mount('?month=2026-09&view=extras&assignment=extra%3Apending');
  expect(await screen.findByRole('region', { name: 'Extra activity details' })).toBeVisible();
  expect(within(screen.getByRole('region', { name: 'Extra activity details' })).getByText('Submitted for review')).toBeVisible();
  fireEvent.change(screen.getByRole('combobox', { name: 'Choose month' }), { target: { value: '2026-11' } });
  expect(await screen.findByText('Later workshop')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Extra activities' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.queryByText('Independent workshop')).toBeNull();
  expect(screen.getByText('1 extra activity submitted')).toBeVisible();
});

it('shows an empty Extra activities tab and returns to the assignment brief', async () => {
  mount('?month=2026-09&view=extras');
  expect(await screen.findByText('No extra activities submitted this month.')).toBeVisible();
  expect(screen.queryByText('Explain how data informs your marketing decisions.')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'This month' }));
  expect(await screen.findByText('Explain how data informs your marketing decisions.')).toBeVisible();
});

it('keeps a failed Extra activities read visible and retries it without claiming the list is empty', async () => {
  mockRequests({ failed: 'extras' });
  mount('?month=2026-09&view=extras');
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not load extra activities.');
  expect(screen.queryByText('No extra activities submitted this month.')).toBeNull();
  mockRequests({ extras: [uploadedExtra] });
  fireEvent.click(screen.getByRole('button', { name: 'Retry extra activities' }));
  expect(await screen.findByRole('button', { name: /Extra Activity · Independent workshop/ })).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
});

function mockOverdueAssignments() {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-09-27T12:00:00Z'));
  vi.mocked(useMonthlySubmission).mockReturnValue({ real: { ...real, components: [
    ...real.components,
    component('A5', { component: 'Older assignment', week: 'Earlier work', assignmentBrief: 'Work from August.' }),
    component('A6', { component: 'Accepted assignment' }),
    component('A7', { component: 'No due date' }),
    component('A8', { component: 'Due today' }),
  ] }, loading: false, loadError: null, includesDetails: false, refresh: vi.fn() });
  mockRequests({ statuses: { A5: 'rejected', A6: 'accepted', A7: 'draft', A8: 'todo' }, dates: {
    covers: {}, activity_dates: {
      ...metadata.activity_dates,
      A1: { ...metadata.activity_dates.A1, week_end: '2026-09-13', due_timing: 'End of week' },
      A2: { ...metadata.activity_dates.A2, week_end: '2026-09-20', due_timing: 'End of week' },
      A3: { ...metadata.activity_dates.A3, week_end: '2026-10-11', due_timing: 'End of week' },
      A5: { date: '2026-08-24', month: '2026-08', week_end: '2026-08-30', date_source: 'builder_week', due_timing: 'End of week' },
      A6: { date: '2026-08-24', month: '2026-08', week_end: '2026-08-30', date_source: 'builder_week', due_timing: 'End of week' },
      A7: { date: '2026-08-17', month: '2026-08', week_end: '2026-08-23', date_source: 'builder_week' },
      A8: { date: '2026-09-21', month: '2026-09', week_end: '2026-09-27', date_source: 'builder_week', due_timing: 'End of week' },
    },
  } });
}

it('shows accepted extra activities in their submission month, including months without assignments', async () => {
  const activity: ExtraActivity = { activityId: 'extra:example', title: 'Additional research', status: 'accepted',
    submittedAt: '2026-08-31T23:30:00Z', month: '2026-09', answer: 'Recorded work', reflection: '', ksbs: ['K1'], hours: '1.5',
    coachFeedback: 'Evidence accepted', reviewedBy: 'Coach', reviewedAt: '2026-10-01T12:00:00Z' };
  mockRequests({ extras: [activity, { ...activity, activityId: 'extra:later', title: 'Later research', month: '2026-11' },
    { ...activity, activityId: 'extra:pending', title: 'Pending research', status: 'submitted_for_tutor_review' },
    { ...activity, activityId: 'extra:rejected', title: 'Rejected research', status: 'rejected' }] });
  mount();
  const card = await screen.findByRole('button', { name: /Extra Activity · Additional research/ });
  expect(screen.queryByRole('region', { name: 'Extra activity details' })).toBeNull();
  fireEvent.click(card);
  await waitFor(() => expect(card).toHaveAttribute('aria-pressed', 'true'));
  expect(screen.queryByText('Explain how data informs your marketing decisions.')).toBeNull();
  const section = within(screen.getByRole('region', { name: 'Extra activity details' }));
  expect(section.getByText('Evidence accepted')).toBeVisible();
  expect(section.getByText(/01\/09\/2026/)).toBeVisible();
  expect(section.queryByText('Later research')).toBeNull();
  expect(section.queryByText('Pending research')).toBeNull();
  expect(section.queryByText('Rejected research')).toBeNull();
  const filters = within(screen.getByRole('group', { name: 'Filter submissions' }));
  fireEvent.click(filters.getByRole('button', { name: 'Overdue' }));
  expect(screen.queryByRole('button', { name: /Extra Activity · Additional research/ })).toBeNull();
  expect(screen.queryByRole('region', { name: 'Extra activity details' })).toBeNull();
  fireEvent.click(filters.getByRole('button', { name: 'This month' }));
  expect(screen.getByRole('button', { name: /Extra Activity · Additional research/ })).toBeVisible();
  fireEvent.change(screen.getByRole('combobox', { name: 'Choose month' }), { target: { value: '2026-11' } });
  expect(await screen.findByText('Later research')).toBeVisible();
  expect(screen.queryByText('Additional research')).toBeNull();
});

it('shows a backdated extra activity in its selected month while keeping the real submission date', async () => {
  mockRequests({ extras: [{ activityId: 'extra:backdated', title: 'Earlier workshop', status: 'accepted',
    submittedAt: '2026-10-23T13:00:00Z', month: '2026-08', answer: 'Learning completed in August',
    reflection: '', ksbs: [], hours: '1.25', coachFeedback: null, reviewedBy: null, reviewedAt: null }] });
  mount('?month=2026-08');
  expect(await screen.findByRole('button', { name: /Extra Activity · Earlier workshop/ })).toBeVisible();
  expect(screen.getByRole('combobox', { name: 'Choose month' })).toHaveValue('2026-08');
  expect(within(screen.getByRole('region', { name: 'Extra activity details' })).getByText(/23\/10\/2026/)).toBeVisible();
});

it('opens an extra activity directly from its saved selection', async () => {
  mockRequests({ extras: [{ activityId: 'extra:saved', title: 'Saved selection', status: 'accepted', month: '2026-09',
    submittedAt: '2026-09-20T12:00:00Z', answer: 'My work', reflection: '', hours: '1', ksbs: [],
    coachFeedback: null, reviewedBy: null, reviewedAt: null }] });
  mount('?month=2026-09&assignment=extra%3Asaved');
  expect(await screen.findByRole('region', { name: 'Extra activity details' })).toBeVisible();
  expect(screen.getByRole('button', { name: /Extra Activity · Saved selection/ })).toHaveAttribute('aria-pressed', 'true');
});

it('defaults to the chosen month and shows only overdue work requiring learner action across months', async () => {
  mockOverdueAssignments();
  mount('');
  const filters = within(await screen.findByRole('group', { name: 'Filter submissions' }));
  expect(filters.getByRole('button', { name: 'This month' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('combobox', { name: 'Choose month' })).toHaveValue('2026-09');
  expect(screen.getByRole('region', { name: 'Assignments for Month 4 — Martech' })).toBeVisible();
  expect(screen.queryByRole('button', { name: /Older assignment/ })).toBeNull();
  fireEvent.click(filters.getByRole('button', { name: 'Overdue' }));
  const cards = screen.getByRole('region', { name: 'Overdue assignments' });
  expect(within(cards).getByText('2 overdue assignments')).toBeVisible();
  expect(within(cards).getByRole('button', { name: /Older assignment/ })).toBeVisible();
  expect(within(cards).getByRole('button', { name: /Data and insight/ })).toBeVisible();
  expect(within(cards).queryByRole('button', { name: /Digital analytics/ })).toBeNull();
  expect(within(cards).queryByRole('button', { name: /Accepted assignment/ })).toBeNull();
  expect(within(cards).queryByRole('button', { name: /No due date/ })).toBeNull();
  expect(within(cards).queryByRole('button', { name: /Due today/ })).toBeNull();
  expect(within(cards).queryByRole('button', { name: /Next assignment/ })).toBeNull();
  expect(screen.getByRole('link', { name: 'Revise assignment' })).toHaveAttribute('href', '/learner/monthly-submission/commercial/125/A5?month=2026-08');
  const information = screen.getByRole('complementary', { name: 'Assignment information' });
  expect(information).toHaveTextContent('August 2026');
  expect(within(information).getByText('Due date').parentElement).toHaveTextContent('30 August 2026');
  expect(screen.getByRole('combobox', { name: 'Choose month' })).toHaveValue('2026-09');
});

it('opens an overdue assignment from its original month and returns to the chosen month', async () => {
  mockOverdueAssignments();
  mount('?month=2026-09&view=overdue&assignment=A1');
  const filters = within(await screen.findByRole('group', { name: 'Filter submissions' }));
  expect(filters.getByRole('button', { name: 'Overdue' })).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: /Older assignment/ }));
  expect(await screen.findByText('Work from August.')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Revise assignment' })).toHaveAttribute('href', '/learner/monthly-submission/commercial/125/A5?month=2026-08');
  fireEvent.click(filters.getByRole('button', { name: 'This month' }));
  expect(screen.getByRole('region', { name: 'Assignments for Month 4 — Martech' })).toBeVisible();
  expect(screen.queryByRole('button', { name: /Older assignment/ })).toBeNull();
  fireEvent.change(screen.getByRole('combobox', { name: 'Choose month' }), { target: { value: '2026-10' } });
  expect(screen.getByRole('link', { name: 'Start assignment' })).toHaveAttribute('href', '/learner/monthly-submission/commercial/125/A3?month=2026-10');
});

it('shows an empty overdue state when no assignments have an authored due date', async () => {
  mount();
  fireEvent.click(within(await screen.findByRole('group', { name: 'Filter submissions' })).getByRole('button', { name: 'Overdue' }));
  expect(screen.getByRole('status')).toHaveTextContent('No overdue assignments with a confirmed due date.');
  expect(screen.queryByRole('link', { name: 'Continue assignment' })).toBeNull();
});

it('starts on the next assignment month without adding an empty current month', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-08-15T12:00:00Z'));
  mount('');
  const monthSelect = await screen.findByRole('combobox', { name: 'Choose month' });
  expect(monthSelect).toHaveValue('2026-09');
  expect(within(monthSelect).getAllByRole('option').map(option => (option as HTMLOptionElement).value))
    .toEqual(['2026-09', '2026-10', '']);
  expect(screen.getByRole('link', { name: 'Continue assignment' })).toHaveAttribute('href', '/learner/monthly-submission/commercial/125/A1?month=2026-09');
});

it.each(['commercial', 'apprenticeship'] as const)('orders assignment months across years and ignores an empty saved month for %s', async kind => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-11-12T12:00:00Z'));
  vi.mocked(useResolvedLearner).mockReturnValue({ kind, id: '125' });
  vi.mocked(useMonthlySubmission).mockReturnValue({ real: { ...real, components: [component('A1'), component('A2'), component('A3')] },
    loading: false, loadError: null, includesDetails: false, refresh: vi.fn() });
  sessionStorage.setItem(`monthly-assignment-selection:${kind}:125`, JSON.stringify({ month: '2026-11' }));
  mockRequests({ dates: { covers: {}, activity_dates: {
    A1: { date: '2027-09-01', month: '2027-09', date_source: 'builder_week' },
    A2: { date: '2026-12-01', month: '2026-12', date_source: 'builder_week' },
    A3: { date: '2027-07-01', month: '2027-07', date_source: 'builder_week' },
  } } });
  mount('');
  const monthSelect = await screen.findByRole('combobox', { name: 'Choose month' });
  expect(within(monthSelect).getAllByRole('option').map(option => option.textContent))
    .toEqual(['December 2026', 'July 2027', 'September 2027']);
  expect(monthSelect).toHaveValue('2026-12');
  fireEvent.change(monthSelect, { target: { value: '2027-09' } });
  expect(screen.getByRole('link', { name: 'Continue assignment' }))
    .toHaveAttribute('href', `/learner/monthly-submission/${kind}/125/A1?month=2027-09`);
});

it('keeps undated work available through the month chooser', async () => {
  // Unscheduled work stays accessible without inventing a current-month group.
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-09-15T12:00:00Z'));
  vi.mocked(useMonthlySubmission).mockReturnValue({ real: { ...real, components: [component('A4', { component: 'Undated assignment' })] },
    loading: false, loadError: null, includesDetails: false, refresh: vi.fn() });
  mount('');
  const monthSelect = await screen.findByRole('combobox', { name: 'Choose month' });
  expect(monthSelect).toHaveValue('');
  expect(within(monthSelect).getAllByRole('option')).toHaveLength(1);
  expect(within(monthSelect).getByRole('option', { name: 'Not scheduled' })).toBeVisible();
  expect(screen.getByRole('link', { name: 'Start assignment' })).toHaveAttribute('href', '/learner/monthly-submission/commercial/125/A4');
});

it.each([
  { status: 'submitted_for_tutor_review', count: 2, label: '2 submissions' },
  { status: 'draft', count: 1, label: '1 submission' },
  { status: 'draft', count: 0, label: '0 submissions' },
])('shows the recorded submission count on the card and details: $status / $count', async ({ status, count, label }) => {
  mockRequests({ statuses: { A1: status }, counts: { A1: count, A2: 3 } });
  mount('?month=2026-09&assignment=A1');
  expect(await screen.findAllByText(label)).toHaveLength(2);
  const cards = screen.getByRole('region', { name: 'Assignments for Month 4 — Martech' });
  expect(within(cards).getByRole('button', { name: /Data and insight/, pressed: true })).toHaveTextContent(label);
  expect(within(screen.getByRole('complementary', { name: 'Assignment information' })).getByText(label)).toBeVisible();
  expect(screen.getAllByText('3 submissions')).toHaveLength(1);
});

it('shows the latest submission hours beside history without adding retry hours or changing planned hours', async () => {
  const attempt: SubmissionAttempt = { number: 1, status: 'rejected', actualTimeHours: '0.5',
    submittedAt: '2026-09-10T12:00:00Z', reviewedAt: null, reviewedBy: '', coachFeedback: '', answer: 'Earlier work' };
  mockRequests({ statuses: { A1: 'accepted' }, counts: { A1: 2, A3: 0 }, attempts: { A1: [attempt,
    { ...attempt, number: 2, status: 'accepted', actualTimeHours: '1.25', answer: 'Updated work' }] } });
  mount('?month=2026-09&assignment=A1');
  const information = await screen.findByRole('complementary', { name: 'Assignment information' });
  expect(await within(information).findByText('1 hour 15 minutes')).toBeVisible();
  expect(within(information).getByText('Submission 2 · Latest submission')).toBeVisible();
  expect(within(information).getByText('7 hours')).toBeVisible();
  expect(within(screen.getByRole('article', { name: 'Submission 1' })).getByText('30 minutes')).toBeVisible();
  fireEvent.change(screen.getByRole('combobox', { name: 'Choose month' }), { target: { value: '2026-10' } });
  expect(within(information).getByText('Not submitted yet')).toBeVisible();
  expect(within(information).queryByText('1 hour 15 minutes')).toBeNull();
});

it('shows unavailable actual hours when submission history cannot load', async () => {
  mockRequests({ statuses: { A1: 'accepted' }, counts: { A1: 1 }, failed: 'history' });
  mount('?month=2026-09&assignment=A1');
  const information = await screen.findByRole('complementary', { name: 'Assignment information' });
  expect(await within(information).findByText('Unavailable')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Retry submissions' })).toBeVisible();
});

it('groups distinct assignments by plan month, deduplicates IDs and switches the full brief', async () => {
  mount();
  const monthSelect = await screen.findByRole('combobox', { name: 'Choose month' });
  expect(within(monthSelect).getAllByRole('option')).toHaveLength(3);
  expect(monthSelect).toHaveValue('2026-09');
  expect(within(monthSelect).getAllByRole('option')[0]).toHaveTextContent('September 2026 — Month 4 — Martech');
  expect(screen.getByRole('region', { name: 'Selected submission month' })).toHaveTextContent('2 assignments · 1 submitted');
  // The brief is read for the selected assignment after the list renders.
  expect(await screen.findByText('Explain how data informs your marketing decisions.')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Continue assignment' })).toHaveAttribute('href', '/learner/monthly-submission/commercial/125/A1?month=2026-09');
  const info = screen.getByRole('complementary', { name: 'Assignment information' });
  expect(within(info).getByText('7 hours')).toBeVisible();
  expect(within(info).getByText('9 September 2026')).toBeVisible();
  expect(within(info).queryByText('42 hours')).toBeNull();
  const rows = screen.getByRole('region', { name: 'Assignments for Month 4 — Martech' });
  fireEvent.click(within(rows).getByRole('button', { name: /Digital analytics/ }));
  expect(await screen.findByText('Evaluate the analytics tools.')).toBeVisible();
  expect(screen.getByRole('link', { name: 'View submission' })).toHaveAttribute('href', '/learner/monthly-submission/commercial/125/A2?month=2026-09');
  fireEvent.change(monthSelect, { target: { value: '2026-10' } });
  expect(screen.getByRole('region', { name: 'Selected submission month' })).toHaveTextContent('October 2026');
  expect(screen.getByRole('link', { name: 'Start assignment' })).toHaveAttribute('href', '/learner/monthly-submission/commercial/125/A3?month=2026-10');
  expect(screen.queryByRole('button', { name: /Digital analytics/ })).toBeNull();
});

it('opens Student Support with the learner, assignment and Training Plan month in the notes', async () => {
  mount();
  const link = await screen.findByRole('link', { name: 'Book 1:1 coach support' });
  const url = new URL(link.getAttribute('href')!, 'http://localhost');
  expect(url.pathname).toBe('/learner/calendar');
  expect(url.searchParams.get('book')).toBe('student-support');
  expect(url.searchParams.get('kind')).toBe('commercial');
  expect(url.searchParams.get('learner')).toBe('125');
  expect(url.searchParams.get('notes')).toContain('Assignment 22\nMonth 4 — Martech');
  expect(url.searchParams.get('notes')).toContain('Data, Insight and Analytics');
});

it('does not invent a month from import dates and keeps support available for missing briefs', async () => {
  mount('?month=');
  expect(await screen.findByRole('button', { name: 'Awaiting assignment brief' })).toBeDisabled();
  expect(screen.getByText('These assignments do not have a confirmed Training Plan date yet.')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Book 1:1 coach support' })).toBeVisible();
  expect(screen.queryByText('August 2026')).toBeNull();
  expect(screen.queryByRole('button', { name: 'View file' })).toBeNull();
  expect(screen.queryByRole('link', { name: 'Download file' })).toBeNull();
});

it('makes file-only briefs available to view, download and start, resetting preview when the assignment changes', async () => {
  const firstUrl = '/curriculum_api/curriculum/uploads/Assignment%20instructions.docx';
  const secondUrl = '/curriculum_api/curriculum/uploads/worksheet.pdf';
  const attachedReal = { ...real, components: [
    component('A1', { assignmentBrief: null, resourceUrl: firstUrl, downloadAllowed: false }),
    component('A2', { week: 'Digital analytics', resourceUrl: secondUrl, fileName: 'Analytics worksheet.pdf' }),
  ] };
  vi.mocked(useMonthlySubmission).mockReturnValue({ real: attachedReal, loading: false, loadError: null, includesDetails: false, refresh: vi.fn() });
  mockRequests({ statuses: { A1: 'todo' } });
  mount();
  expect(await screen.findByText('Read the attached file for the assignment instructions, then start your submission.')).toBeVisible();
  expect(screen.getByText('Assignment instructions.docx')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Start assignment' })).toHaveAttribute('href', '/learner/monthly-submission/commercial/125/A1?month=2026-09');
  const download = screen.getByRole('link', { name: 'Download file' });
  expect(download).toHaveAttribute('href', firstUrl);
  expect(download).toHaveAttribute('download', 'Assignment instructions.docx');
  expect(screen.queryByTestId('attachment-preview')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'View file' }));
  expect(await screen.findByTestId('attachment-preview')).toHaveAttribute('data-url', firstUrl);
  expect(screen.getByRole('button', { name: 'Hide preview' })).toHaveAttribute('aria-expanded', 'true');
  fireEvent.click(screen.getByRole('button', { name: 'Hide preview' }));
  expect(screen.queryByTestId('attachment-preview')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'View file' }));
  fireEvent.click(screen.getByRole('button', { name: /Digital analytics/ }));
  expect(await screen.findByText('Explain how data informs your marketing decisions.')).toBeVisible();
  expect(screen.getByText('Analytics worksheet.pdf')).toBeVisible();
  expect(screen.queryByTestId('attachment-preview')).toBeNull();
  expect(screen.getByRole('button', { name: 'View file' })).toHaveAttribute('aria-expanded', 'false');
  expect(screen.getByRole('link', { name: 'Download file' })).toHaveAttribute('href', secondUrl);
  expect(screen.getByRole('link', { name: 'Download file' })).toHaveAttribute('download', 'Analytics worksheet.pdf');
});

it('keeps assignments accessible when dates fail and retries the source', async () => {
  mockRequests({ failed: 'dates' });
  mount();
  expect(await screen.findByRole('alert')).toHaveTextContent('Assignment dates could not be loaded.');
  expect(screen.getByRole('link', { name: 'Continue assignment' })).toBeVisible();
  mockRequests();
  fireEvent.click(screen.getByRole('button', { name: 'Retry plan details' }));
  expect(await screen.findByRole('region', { name: 'Assignments for Month 4 — Martech' })).toBeVisible();
});

it('keeps unknown saved work openable if statuses fail, including a removed brief', async () => {
  mockRequests({ failed: 'statuses' });
  mount('?month=');
  expect(await screen.findByRole('alert')).toHaveTextContent('Submission statuses could not be loaded.');
  expect(screen.getByRole('link', { name: 'Open assignment' })).toHaveAttribute('href', '/learner/monthly-submission/commercial/125/A4');
});

it('renders and sanitises authored HTML without losing the question or KSBs', async () => {
  const htmlReal = { ...real, components: [component('A1', { assignmentBriefHtml: '<p onclick="alert(1)">Describe <strong>your evidence</strong>.</p><script>alert(1)</script>',
    ksbMappings: [{ code: 'K1', description: 'Data analysis', classification: 'main', weight: 1 }] })] };
  vi.mocked(useMonthlySubmission).mockReturnValue({ real: htmlReal, loading: false, loadError: null, includesDetails: false, refresh: vi.fn() });
  const { container } = mount();
  expect(await screen.findByText('your evidence')).toHaveProperty('tagName', 'STRONG');
  expect(container.querySelector('[onclick],script')).toBeNull();
  expect(screen.getByText('K1')).toHaveAttribute('title', 'Data analysis');
});

it('uses the current, next or most recent scheduled month and rejects ambiguous dates', () => {
  const groups = groupMonthlyAssignments(real, metadata, contract, {});
  expect(defaultAssignmentMonth(groups, new Date('2026-09-01T10:00:00Z'))?.month).toBe('2026-09');
  expect(defaultAssignmentMonth(groups, new Date('2026-07-01T10:00:00Z'))?.month).toBe('2026-09');
  expect(defaultAssignmentMonth(groups, new Date('2027-01-01T10:00:00Z'))?.month).toBe('2026-10');
  const ambiguous = { ...metadata, activity_dates: { A1: { date: '2026-09-01', date_needs_review: true, date_source: 'builder_section_title' } } };
  expect(groupMonthlyAssignments({ ...real, components: [component('A1')] }, ambiguous, contract, {})[0].month).toBe('');
});

it('uses the authored end-of-week due date and the UK calendar day for overdue work', () => {
  const dates: CoverMetadata = { covers: {}, activity_dates: {
    A1: { date: '2026-03-23', week_end: '2026-03-29', due_timing: 'End of week', date_source: 'builder_week' },
    A2: { date: '2026-03-23', week_end: '2026-03-29', date_source: 'builder_week' },
  } };
  const rows = groupMonthlyAssignments({ ...real, components: real.components.slice(0, 2) }, dates, contract,
    { A1: 'draft', A2: 'todo' })[0].assignments;
  expect(rows[0].dueDate).toBe('2026-03-29');
  expect(rows[1].dueDate).toBe('');
  expect(assignmentToday(new Date('2026-03-29T22:30:00Z'))).toBe('2026-03-29');
  expect(assignmentToday(new Date('2026-03-29T23:30:00Z'))).toBe('2026-03-30');
  expect(isOverdueAssignment(rows[0], '2026-03-29')).toBe(false);
  expect(isOverdueAssignment(rows[0], '2026-03-30')).toBe(true);
  expect(isOverdueAssignment({ ...rows[0], status: 'submitted_for_tutor_review' }, '2026-03-30')).toBe(false);
  expect(isOverdueAssignment({ ...rows[0], status: 'accepted' }, '2026-03-30')).toBe(false);
  expect(isOverdueAssignment(rows[1], '2026-03-30')).toBe(false);
});

it('shows the actual marking result and reviewer in the assignment feedback dialog', async () => {
  const markedReal = { ...real, componentMarkingStatus: { A1: { status: 'accepted', feedback: 'Clear analysis with relevant workplace evidence.',
    reviewedBy: 'Sam Taylor', reviewedAt: '2026-09-13T12:00:00Z' } } };
  vi.mocked(useMonthlySubmission).mockReturnValue({ real: markedReal, loading: false, loadError: null, includesDetails: false, refresh: vi.fn() });
  mockRequests({ statuses: { A1: 'accepted' } });
  mount('?month=2026-09&assignment=A1');
  const trigger = await screen.findByRole('button', { name: 'Feedback' });
  await waitFor(() => expect(trigger).toBeEnabled());
  expect(screen.queryByText('Clear analysis with relevant workplace evidence.')).not.toBeInTheDocument();
  fireEvent.click(trigger);
  const result = within(screen.getByRole('dialog', { name: 'Assignment feedback' })).getByRole('region', { name: 'Assignment marking result' });
  expect(within(result).getByText('Accepted')).toBeVisible();
  expect(within(result).getByText('Clear analysis with relevant workplace evidence.')).toBeVisible();
  expect(within(result).getByText('Reviewed by Sam Taylor')).toBeVisible();
  expect(within(result).getByText('13 September 2026')).toBeVisible();
  expect(within(result).queryByRole('button', { name: 'View full feedback' })).toBeNull();
});

it('shows complete feedback in the dialog and resets it on assignment changes', async () => {
  const markedReal = { ...real, componentMarkingStatus: {
    A1: { status: 'referred', feedback: 'Add measurable outcomes.\nProvide supporting evidence.\nExplain the benefit to your employer.', reviewedBy: 'Sam Taylor', reviewedAt: null },
    A2: { status: 'accepted', feedback: 'Good evaluation.\nStrong evidence.\nClear application to your role.', reviewedBy: 'Jo Smith', reviewedAt: null },
  } };
  vi.mocked(useMonthlySubmission).mockReturnValue({ real: markedReal, loading: false, loadError: null, includesDetails: false, refresh: vi.fn() });
  mockRequests({ statuses: { A1: 'referred', A2: 'accepted' } });
  mount();
  const firstTrigger = await screen.findByRole('button', { name: 'Feedback' });
  await waitFor(() => expect(firstTrigger).toBeEnabled());
  fireEvent.click(firstTrigger);
  expect(within(screen.getByRole('dialog')).getByText(/Explain the benefit to your employer/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Close feedback' }));
  fireEvent.click(screen.getByRole('button', { name: /Digital analytics/ }));
  const nextTrigger = await screen.findByRole('button', { name: 'Feedback' });
  await waitFor(() => expect(nextTrigger).toBeEnabled());
  fireEvent.click(nextTrigger);
  const nextResult = within(screen.getByRole('dialog')).getByRole('region', { name: 'Assignment marking result' });
  expect(within(nextResult).getByText(/Good evaluation/)).toBeVisible();
  expect(within(nextResult).queryByText(/Add measurable outcomes/)).toBeNull();
});

it('distinguishes an unmarked draft from an assignment awaiting review', async () => {
  mount();
  const draftTrigger = await screen.findByRole('button', { name: 'Feedback' });
  await waitFor(() => expect(draftTrigger).toBeEnabled());
  fireEvent.click(draftTrigger);
  const result = within(screen.getByRole('dialog')).getByRole('region', { name: 'Assignment marking result' });
  expect(within(result).getByText('Draft ? not submitted for review')).toBeVisible();
  expect(within(result).getByText('Your assignment is still a draft. Submit it when you are ready for your coach to review it.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Close feedback' }));
  fireEvent.click(screen.getByRole('button', { name: /Digital analytics/ }));
  const pendingTrigger = await screen.findByRole('button', { name: 'Feedback' });
  await waitFor(() => expect(pendingTrigger).toBeEnabled());
  fireEvent.click(pendingTrigger);
  const pending = within(screen.getByRole('dialog')).getByRole('region', { name: 'Assignment marking result' });
  expect(within(pending).getByText('Awaiting coach review')).toBeVisible();
  expect(within(pending).queryByRole('button')).toBeNull();
});


it('places the selected brief before the month assignment choices', async () => {
  mount();
  const choices = await screen.findByRole('group', { name: 'Filter submissions' });
  const brief = await screen.findByText('Explain how data informs your marketing decisions.');
  expect(brief.compareDocumentPosition(choices) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.queryByText('Assignments this month')).not.toBeInTheDocument();
});

it('remembers the selected assignment when returning without query parameters', async () => {
  const first = mount();
  fireEvent.click(await screen.findByRole('button', { name: /Digital analytics/ }));
  first.unmount();
  mount('');
  expect(await screen.findByText('Evaluate the analytics tools.')).toBeVisible();
  expect(screen.getByRole('button', { name: /Digital analytics/ })).toHaveAttribute('aria-pressed', 'true');
});

it.each(['commercial', 'apprenticeship'] as const)('preserves an explicit %s choice while extra activities are still arriving', async kind => {
  vi.mocked(useResolvedLearner).mockReturnValue({ kind, id: '125' });
  const normalReads = mockRequests();
  let finishExtras!: (response: unknown) => void;
  const pendingExtras = new Promise(resolve => { finishExtras = resolve; });
  vi.stubGlobal('fetch', vi.fn((url: string) => url.includes('/reflection/extra-activities/') ? pendingExtras : normalReads(url)));
  const first = render(<MemoryRouter initialEntries={['/learner/monthly-submission?month=2026-09']}>
    <MonthlySubmissionPage /><SelectionAddress />
  </MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: /Digital analytics/ }));
  expect(await screen.findByText('Evaluate the analytics tools.')).toBeVisible();
  await act(async () => { finishExtras({ ok: true, json: async () => ({ activities: [uploadedExtra] }) }); });
  expect(screen.getByLabelText('Submission address')).toHaveTextContent('assignment=A2');
  expect(screen.getByRole('button', { name: /Digital analytics/ })).toHaveAttribute('aria-pressed', 'true');
  expect(JSON.parse(sessionStorage.getItem(`monthly-assignment-selection:${kind}:125`)!)).toEqual({ month: '2026-09', assignment: 'A2' });
  expect(sessionStorage.getItem(`monthly-assignment-selection:${kind}:999`)).toBeNull();
  first.unmount();
  mount('');
  expect(await screen.findByText('Evaluate the analytics tools.')).toBeVisible();
});

it('does not navigate just to select a default and respects browser history for explicit choices', async () => {
  render(<MemoryRouter initialEntries={[
    '/learner/monthly-submission?month=2026-09',
    '/learner/monthly-submission?month=2026-09&assignment=A2',
  ]} initialIndex={0}><MonthlySubmissionPage /><SelectionAddress /></MemoryRouter>);
  expect(await screen.findByText('Explain how data informs your marketing decisions.')).toBeVisible();
  expect(screen.getByLabelText('Submission address')).toHaveTextContent(/^\?month=2026-09$/);
  fireEvent.click(screen.getByRole('button', { name: 'Next selection' }));
  expect(await screen.findByText('Evaluate the analytics tools.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Previous selection' }));
  expect(await screen.findByText('Explain how data informs your marketing decisions.')).toBeVisible();
  expect(screen.getByLabelText('Submission address')).toHaveTextContent(/^\?month=2026-09$/);
});

it('honours explicit links over saved selection and ignores another learner selection', async () => {
  sessionStorage.setItem('monthly-assignment-selection:commercial:125', JSON.stringify({ month: '2026-09', assignment: 'A2' }));
  const first = mount('?month=2026-09&assignment=A1');
  expect(await screen.findByText('Explain how data informs your marketing decisions.')).toBeVisible();
  first.unmount();
  sessionStorage.removeItem('monthly-assignment-selection:commercial:125');
  sessionStorage.setItem('monthly-assignment-selection:commercial:999', JSON.stringify({ month: '2026-09', assignment: 'A2' }));
  mount('?month=2026-09');
  expect(await screen.findByText('Explain how data informs your marketing decisions.')).toBeVisible();
});


it('opens the extra activity form beside the month selector for this learner', async () => {
  mockRequests(); mount();
  const link = await screen.findByRole('link', { name: /Extra activities/ });
  expect(link).toHaveAttribute('href', '/learner/monthly-submission/commercial/125/extra-activities');
  expect(screen.getByRole('combobox', { name: 'Choose month' })).toBeInTheDocument();
});

const planContract = { ...contract, months: { ...contract.months, '2026-09': { ...contract.months['2026-09'], activities: [
  { date: '2026-09-02', title: 'Data, Insight and Analytics - Attendance', method: 'Attendance', hours: 6 },
  { date: '2026-09-09', title: 'Data, Insight and Analytics - Coach Led Assignment', method: 'Coach Led Assignment', hours: 7 },
  { date: '2026-09-16', title: 'Data, Insight and Analytics (Coach-Led Assignment)', method: 'Coach Led Assignment', hours: 7 },
  { date: '2026-09-23', title: 'September - Assignment', method: 'Assignment', hours: 2 },
  { date: '2026-09-30', title: 'LMS Activity', method: 'LMS Activity', hours: 4 },
] } } };
const mockPlan = (components: LearnerComponentEntry[]) => vi.mocked(useMonthlySubmission).mockReturnValue({
  real: { ...real, components }, loading: false, loadError: null, includesDetails: false, refresh: vi.fn() });

it('reads the assignment a Training Plan month names from its coach-led assignment rows only', () => {
  expect(trainingPlanAssignments(planContract.months['2026-09'])).toEqual(['Data, Insight and Analytics']);
  expect(trainingPlanAssignments(contract.months['2026-09'])).toEqual([]);
  expect(trainingPlanAssignments(undefined)).toEqual([]);
  const groups = groupMonthlyAssignments(real, metadata, planContract, {});
  expect(groups.find(group => group.month === '2026-09')?.planAssignments).toEqual(['Data, Insight and Analytics']);
  expect(groups.find(group => group.month === '2026-10')?.planAssignments).toEqual([]);
});

it('lists all assignments regardless of the legacy flag, under the titles learners were given', async () => {
  mockPlan([component('A1'), component('A2', { week: 'Digital analytics', monthlyAssignment: true,
    component: 'Assignment · Month 4 coach led assignment', assignmentBrief: 'Evaluate the analytics tools.' }), component('R1', { type: 'reading' })]);
  mount('?month=2026-09&assignment=A2');
  const cards = await screen.findByRole('region', { name: 'Assignments for Month 4 — Martech' });
  expect(within(cards).getByRole('button', { name: /Month 4 coach led assignment/ })).toBeVisible();
  expect(within(cards).getByRole('button', { name: /Data and insight/ })).toBeVisible();
  expect(within(cards).queryByText(/Assignment ·/)).toBeNull();
  expect(screen.getByRole('heading', { name: 'Month 4 coach led assignment' })).toBeVisible();
  expect(screen.getByRole('region', { name: 'Selected submission month' })).toHaveTextContent('2 assignments · 1 submitted');
  expect(screen.getByRole('link', { name: 'View submission' })).toHaveAttribute('href', '/learner/monthly-submission/commercial/125/A2?month=2026-09');
  expect(groupMonthlyAssignments({ ...real, components: [component('A1'), component('A2', { monthlyAssignment: false })] }, metadata, contract, {})
    .flatMap(group => group.assignments.map(row => row.id))).toEqual(['A1', 'A2']);
});

it.each(['commercial', 'apprenticeship'] as const)('includes week 6 and 7 assignments alongside existing work in the same month for %s learners', async kind => {
  vi.mocked(useResolvedLearner).mockReturnValue({ kind, id: '125' });
  const msp = component('MSP-1', { moduleId: 'MSP', module: 'Managing Successful Programmes',
    weekId: 'MSP-W6', week: 'Week 06: Justification', component: 'Assignment 1 — Brambleford', monthlyAssignment: false });
  const sp = component('SP-1', { moduleId: 'SP', module: 'PMI-SP Scheduling Professional',
    weekId: 'SP-W7', week: 'Week 07: Testing Resource Feasibility', component: 'TARP Assignment 1 — Recovery Schedule' });
  mockPlan([component('A1', { monthlyAssignment: true }), component('A2', { week: 'Digital analytics', monthlyAssignment: true }), msp, sp, msp,
    component('R1', { type: 'reading', monthlyAssignment: true })]);
  mockRequests({ dates: { covers: {}, activity_dates: {
    A1: { date: '2026-10-07', month: '2026-10', date_source: 'builder_week' },
    A2: { date: '2026-10-14', month: '2026-10', date_source: 'builder_week' },
    'MSP-1': { date: '2026-10-19', month: '2026-10', date_source: 'builder_week' },
    'SP-1': { date: '2026-10-26', month: '2026-10', date_source: 'builder_week' },
  } } });
  mount('?month=2026-10');
  const cards = within(await screen.findByRole('region', { name: 'Assignments for October 2026' }));
  expect(cards.getAllByRole('button', { name: /View details|Selected/ })).toHaveLength(4);
  expect(screen.getByRole('region', { name: 'Selected submission month' })).toHaveTextContent('4 assignments · 1 submitted');
  for (const [title, id] of [['Assignment 1 — Brambleford', 'MSP-1'], ['TARP Assignment 1 — Recovery Schedule', 'SP-1']]) {
    fireEvent.click(cards.getByRole('button', { name: new RegExp(title) }));
    expect(screen.getByRole('link', { name: 'Start assignment' })).toHaveAttribute('href', `/learner/monthly-submission/${kind}/125/${id}?month=2026-10`);
  }
  fireEvent.click(cards.getByRole('button', { name: /Digital analytics/ }));
  expect(screen.getByRole('link', { name: 'View submission' })).toHaveAttribute('href', `/learner/monthly-submission/${kind}/125/A2?month=2026-10`);
  fireEvent.click(cards.getByRole('button', { name: /Data and insight/ }));
  expect(screen.getByRole('link', { name: 'Continue assignment' })).toHaveAttribute('href', `/learner/monthly-submission/${kind}/125/A1?month=2026-10`);
});

it('labels the Training Plan assignment and shows the options and their instructions before starting', async () => {
  mockPlan([component('A1', { assignmentTopics: [
    { id: '1', name: 'Campaign review', question: 'Review a recent campaign.', instructions: 'Use the STAR format.', resources: [] },
    { id: '2', name: 'Data audit', question: '<p>Audit your <strong>data sources</strong>.</p>', instructions: '', resources: [] },
  ] })]);
  mockRequests({ contract: planContract });
  mount();
  const labels = await screen.findAllByText(/Assignment in your training plan:/);
  expect(labels).toHaveLength(2);
  for (const label of labels) expect(label).toHaveTextContent('Assignment in your training plan: Data, Insight and Analytics');
  expect(screen.getAllByText(/Data, Insight and Analytics/)).toHaveLength(2);
  const options = screen.getByRole('region', { name: 'Assignment options' });
  expect(within(options).getByText('Topic 1 — Campaign review')).toBeVisible();
  expect(within(options).getByText('Review a recent campaign.')).toBeVisible();
  expect(within(options).getByText('Use the STAR format.')).toBeVisible();
  expect(within(options).getByText('Topic 2 — Data audit')).toBeVisible();
  expect(within(options).getByText('data sources')).toHaveProperty('tagName', 'STRONG');
  expect(screen.queryByRole('region', { name: 'Instructions' })).toBeNull();
});

it('shows a single topic as the assignment itself, with its instructions and the imported links as resources', async () => {
  const imported = '<p><strong>Additional materials</strong></p><ul><li><a href="https://old.example.test/guide.pdf" target="_blank" rel="noreferrer">Guide &amp; template</a></li></ul>';
  mockPlan([component('A1', { assignmentBrief: 'An older copy of the brief.', assignmentTopics: [
    { id: '1', name: '', question: 'Explain how data informs your marketing decisions.', instructions: `<p>Write 800 words.</p>${imported}`, resources: [] },
  ] })]);
  mount();
  expect(await screen.findByText('Explain how data informs your marketing decisions.')).toBeVisible();
  expect(screen.queryByText('An older copy of the brief.')).toBeNull();
  expect(screen.getByRole('region', { name: 'Instructions' })).toHaveTextContent('Write 800 words.');
  expect(screen.getByRole('region', { name: 'Instructions' })).not.toHaveTextContent('Additional materials');
  expect(within(screen.getByRole('region', { name: 'Resources' })).getByRole('link', { name: /Guide & template/ }))
    .toHaveAttribute('href', 'https://old.example.test/guide.pdf');
  expect(screen.queryByRole('region', { name: 'Assignment options' })).toBeNull();
  expect(screen.queryByText(/Assignment in your training plan/)).toBeNull();
});

it('reads scoped assignment dates instead of subject-covers or learner detail', async () => {
  const fetcher = mockRequests();
  mount();
  expect(await screen.findByRole('combobox', { name: 'Choose month' })).toHaveValue('2026-09');
  const urls = fetcher.mock.calls.map(([url]) => String(url));
  expect(urls).toContain('/learner_api/monthly-submission/commercial/125/dates/');
  expect(urls.some(url => url.includes('/subject-covers/'))).toBe(false);
  expect(urls.some(url => url.includes('/learner-detail/'))).toBe(false);
});

it('keeps the existing dates error and retry when the scoped dates read fails', async () => {
  const fetcher = mockRequests({ failed: 'dates' });
  mount('?month=');
  const alert = await screen.findByText('Assignment dates could not be loaded.');
  expect(alert).toBeVisible();
  mockRequests();
  fireEvent.click(screen.getByRole('button', { name: 'Retry plan details' }));
  await waitFor(() => expect(screen.queryByText('Assignment dates could not be loaded.')).toBeNull());
  expect(fetcher.mock.calls.some(([url]) => String(url).includes('/subject-covers/'))).toBe(false);
});
