import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { Suspense } from 'react';
import { Link, MemoryRouter, useLocation, useParams, useRoutes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import StudentHome from './page';
import { freeCourseProgress } from './freeCourseHours';
import { useLearnerSummaryParam } from '@/hooks/useLearnerSummaryParam';
import { studentWorkspaceRoutes } from '@/router/studentWorkspaceRoutes';
import { fetchAttendanceWorkspace } from '@/api/attendanceLectures';
import { homeSummary, upcomingSchedule, currentLearningWeek, type OverviewWeek, type UpcomingEvent } from '@/api/learnerOverview';
import { feedbackApi, type LearnerFeedbackListItem } from '@/api/feedback';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';
import { rememberSignedInLearner } from '@/hooks/useMyLearner';
import * as learnerIdentity from '@/hooks/useMyLearner';
import { resetFirstLoginDetailsRedirect } from '@/hooks/useFirstLoginDetailsRedirect';

const state = vi.hoisted(() => ({ profileError: '', name: 'Alex Morgan', role: 'learner', learnerType: 'apprenticeship', firstLoginRequired: false, programmeStatus: 'Active', events: [] as UpcomingEvent[], scheduleError: '', refresh: vi.fn(), modules: [] as OverviewWeek['modules'] }));
const featureFlags = vi.hoisted(() => ({ fullFeedback: true, lectureFeedback: true }));
const progressState = vi.hoisted(() => ({ error: '' }));
vi.mock('@/lib/featureFlags', () => ({
  get LEARNER_FEEDBACK_ENABLED() { return featureFlags.fullFeedback; },
  get LEARNER_POST_LECTURE_FEEDBACK_ENABLED() { return featureFlags.lectureFeedback; },
}));
beforeEach(() => { featureFlags.fullFeedback = true; featureFlags.lectureFeedback = true; progressState.error = ''; });
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ auth: { account: { id: 3, subjectId: 71, learnerType: state.learnerType, role: state.role, displayName: state.name } }, logout: vi.fn(), retryInitialization: vi.fn() }) }));
vi.mock('@/components/SupportChatWidget', () => ({ SupportChatWidget: () => null }));
vi.mock('@/api/feedback', () => ({ feedbackApi: { myForms: vi.fn() } }));
vi.mock('@/api/firstLoginDetails', () => ({ fetchFirstLoginDetails: vi.fn(async () => ({ required: state.firstLoginRequired })) }));
vi.mock('@/hooks/useLearnerSummaryParam', () => ({ useLearnerSummaryParam: vi.fn(() => ({ real: { id: 71, name: state.name, programmeStatus: state.programmeStatus }, loadError: state.profileError, loading: false, refresh: state.refresh })) }));
vi.mock('@/hooks/useLiveLearnerRead', () => ({ useLiveLearnerRead: vi.fn((_kind, _id, _enabled, read) => ({ data: read === freeCourseProgress.read ? { hours: 3, activities: { completed: 0, total: 0 }, modules: { completed: 0, total: 0 } } : read === fetchAttendanceWorkspace ? { modules: [{ id: 'native:M1', title: 'Leadership' }], lectures: Array.from({ length: 10 }, (_, index) => ({ id: String(index), moduleId: 'native:M1', module: 'Leadership', status: index < 8 ? 'completed' : 'upcoming' })) } : { weekStart: '2026-09-07', weekEnd: '2026-09-13', modules: state.modules,
  events: state.events, homeProgress: {
  period: { start: '2026-01-01', end: '2026-09-13' },
  otjh: { actual: 42, submitted: 10, planned: 100, percent: 42, missingPlannedActivities: 0 },
  activities: { completed: 21, total: 50 }, assignments: { completed: 3, total: 6 },
  lectures: { completed: 8, total: 10 }, modules: { completed: 1, total: 5 }, undatedActivities: 0,
} }, loading: false, isFetching: false, error: read === homeSummary.read ? progressState.error : read === upcomingSchedule.read ? state.scheduleError : '', refresh: vi.fn() })) }));
vi.mock('@/pages/workspace/learner/page', () => ({ default: function MockDashboard() {
  const { kind, id } = useParams();
  return <><aside aria-label="Learner sidebar"><Link to={kind && id ? `/workspace/learner/${kind}/${id}` : '/workspace/learner'}>Return home</Link></aside><h1>Dashboard console</h1></>;
} }));
function Location() { const location = useLocation(); return <output data-testid="destination">{location.pathname}{location.search}</output>; }
function page() { return render(<MemoryRouter initialEntries={['/learner/home?kind=commercial&id=999']}><StudentHome/><Location/></MemoryRouter>); }
function WorkspaceRoutes() { return useRoutes(studentWorkspaceRoutes); }
function workspace(path: string) { return render(<MemoryRouter initialEntries={[path]}><Suspense fallback={<p>Loading</p>}><WorkspaceRoutes/></Suspense><Location/></MemoryRouter>); }
beforeEach(() => { resetFirstLoginDetailsRedirect(); state.learnerType = 'apprenticeship'; state.firstLoginRequired = false; state.profileError = ''; state.role = 'learner'; state.programmeStatus = 'Active'; state.events = []; state.scheduleError = ''; state.modules = []; vi.mocked(feedbackApi.myForms).mockResolvedValue({ forms: [] }); rememberSignedInLearner(undefined, undefined); localStorage.clear(); });
afterEach(() => { cleanup(); vi.useRealTimers(); vi.clearAllMocks(); localStorage.clear(); });
describe('connected student home', () => {
  it.each(['commercial', 'apprenticeship'])('loads %s Free Course hours for the authenticated learner and includes them in the progress percentage', learnerType => {
    state.learnerType = learnerType;
    page();
    expect(useLiveLearnerRead).toHaveBeenCalledWith(learnerType, '71', true, freeCourseProgress.read, freeCourseProgress.peek);
    expect(screen.getByText('Total Completed').parentElement).toHaveTextContent('45 h');
    expect(screen.getByText('Training Plan').parentElement).toHaveTextContent('42 h');
    expect(screen.getByText('Free Courses', { selector: 'dt' }).parentElement).toHaveTextContent('3 h');
    expect(screen.getByRole('region', { name: 'Free Courses' })).toBeVisible();
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '45');
  });
  it.each(['staff', 'admin'])('offers a workspace return when %s opens Student Home without a learner', role => {
    state.role = role;
    // The production resolver has no demo fallback for an unselected staff
    // account. Supply that real missing-identity state in this test mode.
    const resolve = vi.spyOn(learnerIdentity, 'useResolvedLearner').mockReturnValue({ kind: undefined, id: undefined });
    try {
      render(<MemoryRouter initialEntries={['/workspace/learner']}><StudentHome/><Location/></MemoryRouter>);
      expect(screen.getByRole('heading', { name: 'No learner selected' })).toBeVisible();
      expect(screen.getByRole('link', { name: 'Return to your workspace' })).toHaveAttribute('href', '/');
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
      expect(useLearnerSummaryParam).not.toHaveBeenCalled();
      expect(useLiveLearnerRead).not.toHaveBeenCalled();
      expect(feedbackApi.myForms).not.toHaveBeenCalled();
    } finally { resolve.mockRestore(); }
  });

  it('resumes saved learning when the independent progress card times out', () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-09-09T12:00:00Z'));
    progressState.error = 'Progress request timed out';
    state.modules = [{ id: 'current:M1', title: 'Leadership', weekLabels: ['Week 2'], completed: 0, total: 3,
      percent: 0, ksbCodes: [], ksbMappingMissing: false }];
    page();
    expect(useLiveLearnerRead).not.toHaveBeenCalledWith('apprenticeship', '71', true, currentLearningWeek.read, currentLearningWeek.peek);
    fireEvent.click(screen.getByRole('link', { name: 'Continue Learning' }));
    expect(screen.getByTestId('destination')).toHaveTextContent('/learner/my-learning?resume=1');
    expect(screen.queryByText('We could not check your learning for this week.')).not.toBeInTheDocument();
  });
  it('uses only the authenticated identity, with real progress and empty events', () => {
    localStorage.setItem('my_learner', JSON.stringify({ kind: 'commercial', id: 999 }));
    page();
    expect(useLearnerSummaryParam).toHaveBeenCalledWith('apprenticeship', '71');
    expect(useLiveLearnerRead).toHaveBeenCalledWith('apprenticeship', '71', true, homeSummary.read, homeSummary.peek);
    expect(useLiveLearnerRead).toHaveBeenCalledWith('apprenticeship', '71', true, upcomingSchedule.read, upcomingSchedule.peek);
    expect(screen.getByRole('heading', { name: 'Alex' })).toBeInTheDocument();
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '45');
    expect(screen.getByRole('link', { name: /8 of 10 Lecture progress.*80% attended/ })).toHaveAttribute('href', '/learner/attendance');
    expect(screen.getByRole('link', { name: /21 of 50 Activities completed/ })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /21 of 50 Activities completed/ })).toHaveAttribute('href', '/learner/my-learning');
    const upcoming = within(screen.getByRole('complementary', { name: 'Upcoming' }));
    expect(upcoming.queryAllByRole('listitem')).toHaveLength(0);
    expect(upcoming.getByText('No sessions, assignments or reviews next week.')).toBeInTheDocument();
    expect(upcoming.getByRole('link', { name: 'View all upcoming events' })).toHaveAttribute('href', '/learner/calendar');
    expect(screen.queryByText(/Jamie|68%|Marketing Principles/)).not.toBeInTheDocument();
    localStorage.removeItem('my_learner');
  });
  it('renders every next-week event the server returned in its chronological order, with working destinations', () => {
    // Wednesday 14 October 2026; next week is Monday 19 to Friday 23 October.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-10-14T09:00:00Z'));
    state.events = [
      { id: 'native:a', type: 'assignment', title: 'My assignment', date: '2026-10-19' },
      { id: 's1', type: 'session', title: 'First lecture', date: '2026-10-20T08:00:00+00:00', componentId: 'LIVE-W2' },
      { id: 'r', type: 'review', title: 'My progress review', date: '2026-10-21T10:00:00+01:00', booked: true },
      { id: 's2', type: 'session', title: 'Second lecture', date: '2026-10-22T08:00:00+00:00', componentId: 'LIVE-W3' },
      { id: 's3', type: 'session', title: 'Friday lecture', date: '2026-10-23T13:00:00+00:00', componentId: 'LIVE-W4' },
    ];
    page();
    const upcoming = within(screen.getByRole('complementary', { name: 'Upcoming' }));
    const rows = upcoming.getAllByRole('listitem');
    expect(rows.map(row => row.getAttribute('aria-label'))).toEqual(
      ['Upcoming assignment', 'Upcoming lecture', 'Upcoming review', 'Upcoming lecture', 'Upcoming lecture']);
    expect(within(rows[0]).getByRole('link')).toHaveAttribute('href', '/learner/monthly-submission');
    expect(within(rows[0]).getByRole('link')).toHaveTextContent('Assignment due');
    expect(within(rows[1]).getByRole('link')).toHaveAttribute('href', '/learner/component/apprenticeship/71/LIVE-W2');
    expect(within(rows[1]).getByRole('link')).toHaveTextContent('Learning session');
    expect(within(rows[2]).getByRole('link')).toHaveTextContent('My progress reviewProgress review');
    expect(within(rows[2]).getByRole('link')).toHaveAttribute('href', '/learner/calendar');
    expect(within(rows[1]).getByText('20 Oct')).toBeInTheDocument();
    expect(within(rows[4]).getByText('Fri')).toBeInTheDocument();
    expect(within(rows[4]).getByRole('link')).toHaveTextContent('Friday lecture');
    expect(within(rows[3]).getByRole('link')).toHaveAttribute('href', '/learner/component/apprenticeship/71/LIVE-W3');
    fireEvent.click(within(rows[4]).getByRole('link'));
    expect(screen.getByTestId('destination')).toHaveTextContent('/learner/component/apprenticeship/71/LIVE-W4');
    expect(upcoming.getByRole('link', { name: 'View all upcoming events' })).toHaveAttribute('href', '/learner/calendar');
    fireEvent.click(within(rows[2]).getByRole('link'));
    expect(screen.getByTestId('destination')).toHaveTextContent('/learner/calendar');
  });
  it.each(['admin', 'staff'])('opens the selected learner live component from a %s preview', async role => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-10-14T09:00:00Z'));
    state.role = role;
    state.events = [{ id: 's1', type: 'session', title: 'Next lecture', date: '2026-10-20T09:00:00Z', componentId: 'LIVE-502' }];
    workspace('/workspace/learner/commercial/502');
    await screen.findByRole('heading', { name: 'Alex' });
    const upcoming = within(screen.getByRole('complementary', { name: 'Upcoming' }));
    fireEvent.click(upcoming.getByRole('link', { name: /Next lecture/ }));
    expect(screen.getByTestId('destination')).toHaveTextContent('/learner/component/commercial/502/LIVE-502');
  });
  it.each([1, 2])('shows only the %i events the server returned, without placeholder rows', count => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-10-14T09:00:00Z'));
    state.events = [
      { id: 'r', type: 'review', title: 'Review to book', date: '2026-10-19', booked: false },
      { id: 's1', type: 'session', title: 'First lecture', date: '2026-10-20T09:00:00+00:00' },
    ].slice(0, count) as UpcomingEvent[];
    page();
    const upcoming = within(screen.getByRole('complementary', { name: 'Upcoming' }));
    expect(upcoming.getAllByRole('listitem')).toHaveLength(count);
    expect(upcoming.getByText('Review to be booked')).toBeInTheDocument();
    expect(upcoming.queryByText('No sessions, assignments or reviews next week.')).not.toBeInTheDocument();
  });
  it('reports a failed upcoming read with a retry instead of an empty card', () => {
    state.scheduleError = 'Unavailable';
    page();
    const upcoming = within(screen.getByRole('complementary', { name: 'Upcoming' }));
    expect(upcoming.getByRole('alert')).toHaveTextContent('Some upcoming activity could not be loaded.');
    expect(upcoming.queryByText('No sessions, assignments or reviews next week.')).not.toBeInTheDocument();
    expect(upcoming.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
  });
  it.each([
    // A learner's own links stay id-free; their pages resolve them from the
    // session, so the address bar never shows their type or id.
    ['Monthly Submission', '/learner/monthly-submission'],
    ['Dashboard', '/workspace/learner/dashboard'], ['Attend or Report Absence', '/learner/attendance'],
    ['Book for Monthly Coaching Session', '/learner/monthly-coaching'],
    ['Feedback', '/learner/feedback'],
  ])('connects %s to its existing LMS route', (label, href) => {
    page();
    const link = screen.getByRole('link', { name: new RegExp(`^${label}`) });
    expect(link).toHaveAttribute('href', href);
    fireEvent.click(link);
    expect(screen.getByTestId('destination')).toHaveTextContent(href);
  });
  it('shows the portal header while keeping the learning navigation in the shield', () => {
    page();
    const header = within(screen.getByRole('banner'));
    expect(header.getByRole('link', { name: 'Kent Business College learner home' })).toBeVisible();
    expect(header.getByText('Learner Portal')).toBeVisible();
    expect(header.getByRole('button', { name: 'Help & Support' })).toBeVisible();
    expect(header.getByRole('button', { name: 'Alex Morgan, account menu' })).toBeVisible();
    expect(header.queryByRole('link', { name: 'Dashboard' })).not.toBeInTheDocument();
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
    expect(screen.queryByRole('search')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('link', { name: 'Dashboard' }));
    expect(screen.getByTestId('destination')).toHaveTextContent('/workspace/learner/dashboard');
  });
  it.each([true, false])('shows the real pending count with full-feedback release=%s and Live Sessions enabled', async fullFeedback => {
    featureFlags.fullFeedback = fullFeedback;
    const pending = { id: 4, title: 'Lecture feedback', description: '', assignedAt: '2026-10-24T09:00:00Z', dueDate: null,
      status: 'not_started', responseId: null, deliveryId: 21, sessionTitle: 'Leadership session', sessionStartsAt: '2026-10-24T08:00:00Z',
      formType: 'post_lecture', moduleName: 'Leadership' } satisfies LearnerFeedbackListItem;
    vi.mocked(feedbackApi.myForms).mockResolvedValue({ forms: [pending, { ...pending, id: 5, deliveryId: 22, status: 'completed' }] });
    page();
    expect(await screen.findByRole('link', { name: 'Feedback, 1 pending' })).toHaveAttribute('href', '/learner/feedback');
  });
  it('continues the signed-in learner’s saved learning, ignoring an identity supplied in the URL', () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-09-09T12:00:00Z'));
    state.modules = [{ id: 'current:M1', title: 'Leadership', weekLabels: ['Week 2'], completed: 0, total: 3,
      percent: 0, ksbCodes: [], ksbMappingMissing: false }];
    page();
    fireEvent.click(screen.getByRole('link', { name: 'Continue Learning' }));
    expect(screen.getByTestId('destination')).toHaveTextContent('/learner/my-learning?resume=1');
  });
  it('shows a retry state if the personal profile fails', () => {
    state.profileError = 'Could not load the current learner'; page();
    expect(screen.queryByRole('heading', { name: 'Alex' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /try again/i })); expect(state.refresh).toHaveBeenCalled();
  });

  it.each(['/workspace/learner', '/learner/home'])('renders the landing page at %s and opens the console only through Dashboard', async path => {
    workspace(path);
    expect(await screen.findByRole('heading', { name: 'Alex' })).toBeVisible();
    expect(screen.queryByRole('complementary', { name: 'Learner sidebar' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View all progress' })).toHaveAttribute('href', '/workspace/learner/dashboard');
    fireEvent.click(screen.getByRole('link', { name: 'Dashboard' }));
    expect(await screen.findByRole('heading', { name: 'Dashboard console' })).toBeVisible();
    expect(screen.getByRole('complementary', { name: 'Learner sidebar' })).toBeVisible();
    expect(screen.getByTestId('destination')).toHaveTextContent('/workspace/learner/dashboard');
    fireEvent.click(screen.getByRole('link', { name: 'Return home' }));
    expect(await screen.findByRole('heading', { name: 'Alex' })).toBeVisible();
  });

  // Student Home opens once an apprentice's programme has started. Before
  // that, each enrolment stage has its own page (requested 2026-09-27; this
  // replaces the earlier "landing page at every stage" rule for apprentices).
  it.each([
    ['Fresh user', '/workspace/learner/dashboard'],
    ['Onboarding', '/learner/onboarding'],
    ['Delivery', '/workspace/learner/dashboard'],
    ['Ready to enrol', '/workspace/learner/dashboard'],
  ])('sends an apprentice at programme status %s to %s instead of the landing page', async (status, destination) => {
    state.programmeStatus = status;
    workspace('/workspace/learner');
    await waitFor(() => expect(screen.getByTestId('destination')).toHaveTextContent(new RegExp(`^${destination}$`)));
    expect(screen.queryByRole('heading', { name: 'Alex' })).not.toBeInTheDocument();
  });

  it('sends a new apprentice to the first-sign-in screens first', async () => {
    state.programmeStatus = 'Fresh user';
    state.firstLoginRequired = true;
    workspace('/workspace/learner');
    await waitFor(() => expect(screen.getByTestId('destination')).toHaveTextContent(/^\/learner\/welcome$/));
  });

  it.each(['Fresh user', 'Onboarding', 'Delivery'])('keeps the landing page as a commercial learner’s entry at programme status %s', async status => {
    state.learnerType = 'commercial';
    state.programmeStatus = status;
    workspace('/workspace/learner');
    expect(await screen.findByRole('heading', { name: 'Alex' })).toBeVisible();
    expect(screen.getByTestId('destination')).toHaveTextContent(/^\/workspace\/learner$/);
  });

  it.each(['admin', 'staff'])('starts a selected %s learner preview at the landing page and keeps its identity in Dashboard', async role => {
    state.role = role;
    workspace('/workspace/learner/commercial/502');
    expect(await screen.findByRole('heading', { name: 'Alex' })).toBeVisible();
    expect(useLearnerSummaryParam).toHaveBeenCalledWith('commercial', '502');
    expect(screen.getByRole('link', { name: 'Dashboard' })).toHaveAttribute('href', '/workspace/learner/dashboard/commercial/502');
    expect(screen.getByRole('link', { name: 'View all progress' })).toHaveAttribute('href', '/workspace/learner/dashboard/commercial/502');
    expect(screen.getByRole('link', { name: 'Feedback' })).toHaveAttribute('href', '/learner/feedback?learnerId=502&kind=commercial');
    // A staff preview keeps the learner in every link, so the sidebar routes to them.
    expect(screen.getByRole('link', { name: /^Attend or Report Absence/ })).toHaveAttribute('href', '/learner/attendance/commercial/502');
    fireEvent.click(screen.getByRole('link', { name: 'Dashboard' }));
    expect(await screen.findByRole('heading', { name: 'Dashboard console' })).toBeVisible();
    fireEvent.click(screen.getByRole('link', { name: 'Return home' }));
    expect(await screen.findByRole('heading', { name: 'Alex' })).toBeVisible();
    expect(screen.getByTestId('destination')).toHaveTextContent('/workspace/learner/commercial/502');
  });

  it('uses the same selected learner for a bare staff workspace entry', async () => {
    state.role = 'admin';
    localStorage.setItem('my_learner', JSON.stringify({ kind: 'apprenticeship', id: '502' }));
    workspace('/workspace/learner');
    expect(await screen.findByRole('heading', { name: 'Alex' })).toBeVisible();
    expect(useLearnerSummaryParam).toHaveBeenCalledWith('apprenticeship', '502');
  });
});
