import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import type { ReactNode } from 'react';
import { fetchLearnerDetail, type LearnerDetail } from '@/api/learnerDetail';
import { submitComponentProgress, type ComponentProgressResponse } from '@/api/components';
import { startTimeTracking, resumeTimeTracking, checkpointTimeTracking } from '@/api/timeTracking';
import { submitVideoProgress, type VideoProgressResponse } from '@/api/videos';
import { fetchEvidence } from '@/api/evidence';
import { readWebPointPlan } from '@/api/webWeekPoints';
import { readLearnerAttendanceMode } from '@/api/learnerAttendanceMode';
import { invalidateLearnerReads } from '@/api/learnerRead';
import { loadLearningReflectionSubmission, saveLearningReflectionSubmission, type StoredLearningReflectionSubmission } from '@/api/reflectionSubmission';
import ComponentViewPage, { ComponentBody } from './page';
import { LearnerProgrammeGate } from '@/components/feature/LearnerProgrammeGate';
import { downloadReadingPdf } from './readingDownloads';
import { clearAllCachedResources } from '@/api/cachedRequest';
const readingPdf = vi.hoisted(() => ({ getPage: vi.fn(), cleanup: vi.fn() }));
const programmeRead = vi.hoisted(() => ({
  real: {}, loading: false, loadError: '', refresh: vi.fn(),
}));
vi.mock('@/hooks/useLearnerSummaryParam', () => ({ useLearnerSummaryParam: () => programmeRead }));
vi.mock('pdfjs-dist', () => ({
  GlobalWorkerOptions: {},
  getDocument: () => ({ promise: Promise.resolve({ numPages: 1, ...readingPdf }) }),
}));

(globalThis as Record<string, unknown>).AppIcon = ({ className }: { className?: string }) => <i className={className} />;

// Current-session fixtures use the approved v2 cutover namespace; legacy v1
// retention is verified separately and must never be adopted as new credit.
const session = vi.hoisted(() => ({
  account: { role: 'learner' as 'learner' | 'admin' | 'staff', subjectType: 'learner', subjectId: 1, learnerRecordId: null as number | null },
  isInitialized: true,
  accessOpen: true,
  outsideWorkingHours: true,
  holidayCalendarReady: true,
  holidays: [] as { start: string; end: string; label?: string }[],
}));

vi.mock('./readingDownloads', async () => ({
  ...await vi.importActual<typeof import('./readingDownloads')>('./readingDownloads'),
  downloadReadingPdf: vi.fn(),
}));

vi.mock('@/api/learnerDetail', () => ({ fetchLearnerDetail: vi.fn() }));
// These completion fixtures have no authored Points. Grouping and its failure
// states are covered separately by the sidebar suites.
vi.mock('@/api/webWeekPoints', () => ({ readWebPointPlan: vi.fn() }));
vi.mock('@/api/learnerAttendanceMode', () => ({ readLearnerAttendanceMode: vi.fn(), peekLearnerAttendanceMode: () => undefined }));
vi.mock('@/api/components', () => ({ submitComponentProgress: vi.fn() }));
vi.mock('@/api/timeTracking', () => ({ startTimeTracking: vi.fn(), resumeTimeTracking: vi.fn(), checkpointTimeTracking: vi.fn() }));
vi.mock('@/api/videos', () => ({ submitVideoProgress: vi.fn() }));
vi.mock('@/api/reflectionSubmission', () => ({ loadLearningReflectionSubmission: vi.fn(), saveLearningReflectionSubmission: vi.fn() }));
vi.mock('@/api/evidence', () => ({
  fetchEvidence: vi.fn(), uploadEvidence: vi.fn(), getEvidenceDownloadUrl: vi.fn(), deleteEvidence: vi.fn(),
}));
vi.mock('@/hooks/useMyLearner', () => ({ rememberLearner: vi.fn() }));
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ auth: { account: session.account }, isInitialized: session.isInitialized }) }));
vi.mock('@/hooks/useComponentAccessWindow', () => ({ useComponentAccessWindow: () => ({ open: session.accessOpen, outsideWorkingHours: session.outsideWorkingHours, holidays: session.holidays, holidayCalendarReady: session.holidayCalendarReady, currentTimeLabel: 'Sunday, 14:02 BST' }) }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children, pageSubtitle }: { children: ReactNode; pageSubtitle: string }) => <main><p>{pageSubtitle}</p>{children}</main> }));
vi.mock('./AssignmentSubmissionWizard', () => ({ AssignmentSubmissionWizard: ({ questionFiles, onSubmitProgress }: {
  questionFiles?: { url: string; fileName: string }[];
  onSubmitProgress: (answers: { assignmentAnswer: string; whatYouLearned: string; businessImpact: string; timeTakenSeconds: number; timeEntrySource: 'input' }) => Promise<void>;
}) => <div>{questionFiles?.map(file => <span key={file.url} data-testid="assignment-instruction" data-url={file.url}>{file.fileName}</span>)}
  <button onClick={() => void onSubmitProgress({ assignmentAnswer: 'Work', whatYouLearned: 'Learning', businessImpact: 'Impact', timeTakenSeconds: 3600, timeEntrySource: 'input' })}>Submit synthetic assignment</button>
</div> }));
vi.mock('@/components/feature/SessionResults', () => ({
  SessionResults: ({ onRecordingWatchTimeChange, recordingDate, recordingsOnly }: {
    onRecordingWatchTimeChange?: (seconds: number) => void; recordingDate?: string; recordingsOnly?: boolean;
  }) => (
    <button type="button" data-recording-date={recordingDate} data-recordings-only={recordingsOnly}
      onClick={() => onRecordingWatchTimeChange?.(37)}>Simulate recording watch</button>
  ),
}));

const liveComponent = (id: string, weekId: string, date: string) => ({
  liveSessionAccess: { open: true, status: 'ready' as const, message: '' },
  componentId: id, component: 'Live Session · Live Teams Session 1', type: 'live_session',
  module: 'Marketing', moduleId: 'M1', week: 'Marketing Week', weekId,
  sessionDate: date, sessionTime: '12:00', durationMinutes: 60,
  expectedOtjh: 2.5, reflectionRequired: false,
});
const component = (id: string, weekId: string) => ({
  componentId: id, component: 'Activity · Learning activity', type: 'activity', description: 'Learning activity',
  module: 'Marketing', moduleId: 'M1', week: 'Marketing Week', weekId,
  expectedOtjh: 2.5, reflectionRequired: false,
});
const first = liveComponent('C1', 'W1', '2026-10-22');
const second = component('C2', 'W2');
const empty = { ...first, componentId: 'EMPTY', component: 'Video · Recorded Session P1', type: 'video' };
const progress = { kind: 'component', componentId: 'C1', timeTaken: '00:20', submittedAt: '2026-09-13T12:58:12Z', passed: null };
const detail = (done = false) => ({
  modules: ['Marketing'],
  week: [{ module: 'Marketing', moduleId: 'M1', week: 'Marketing Week', weekId: 'W1' }, { module: 'Marketing', moduleId: 'M1', week: 'Marketing Week', weekId: 'W2' }],
  components: [first, empty, second], quizAttempts: [], videoProgress: [], componentProgress: done ? [progress] : [], ksbs: [],
}) as unknown as LearnerDetail;

function Location() { return <span data-testid="location">{useLocation().pathname}</span>; }
function mount(id = 'C1', kind = 'apprenticeship') {
  return render(<MemoryRouter initialEntries={[`/learner/component/${kind}/1/${id}`]}>
    <Location /><Routes><Route path="/learner/component/:kind/:id/:componentId" element={<LearnerProgrammeGate><ComponentViewPage /></LearnerProgrammeGate>} /></Routes>
  </MemoryRouter>);
}

async function finish() {
  fireEvent.change(await screen.findByLabelText('Minutes spent'), { target: { value: '20' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm time' }));
}

beforeEach(() => {
  clearAllCachedResources();
  vi.resetAllMocks();
  vi.mocked(readWebPointPlan).mockResolvedValue({ weeks: {} });
  programmeRead.loading = false;
  programmeRead.loadError = '';
  Object.assign(session.account, { role: 'learner', subjectType: 'learner', subjectId: 1, learnerRecordId: null });
  session.isInitialized = true;
  session.accessOpen = true;
  session.outsideWorkingHours = true;
  session.holidayCalendarReady = true;
  session.holidays = [];
  localStorage.clear();
  vi.mocked(fetchLearnerDetail).mockResolvedValue(detail());
  vi.mocked(readLearnerAttendanceMode).mockResolvedValue('live');
  vi.mocked(startTimeTracking).mockResolvedValue({
    sessionId: 'S1', trackingToken: 'token', startedAt: new Date().toISOString(), countingMode: 'visible_page',
  });
  vi.mocked(submitComponentProgress).mockResolvedValue({ record: progress } as unknown as ComponentProgressResponse);
  vi.mocked(fetchEvidence).mockResolvedValue([]);
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValue(null);
});
afterEach(() => { cleanup(); clearAllCachedResources(); vi.restoreAllMocks(); });

it.each(['commercial', 'apprenticeship'])('asks for actual time before completing a zero-time optional video for %s', async kind => {
  const activity = { ...first, type: 'video', component: 'Optional lesson', optionalVideo: true,
    videoUrl: 'https://example.test/lesson.mp4' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [activity] } as LearnerDetail);
  vi.mocked(startTimeTracking).mockResolvedValue({ sessionId: 'optional-session', trackingToken: 'token',
    startedAt: new Date().toISOString(), countingMode: 'active_playback' });
  mount('C1', kind);
  fireEvent.click(await screen.findByRole('button', { name: 'Finish' }));
  expect(await screen.findByText('The timer shows zero. Enter your study time or select Timer to finish without recording time.')).toBeVisible();
  expect(submitVideoProgress).not.toHaveBeenCalled();
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it.each(['commercial', 'apprenticeship'].flatMap(kind => ['upcoming', 'awaiting_recording'].map(status => ({ kind, status }))))(
  'opens a $status $kind lecture but locks time until its recording is ready', async ({ kind, status }) => {
    vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [{ ...first,
      teamsLiveSessionId: 'SERIES', teamsSessionNumber: 1,
      liveSessionAccess: { open: false, status, message: 'Waiting for this session recording.' },
    }] } as LearnerDetail);
    mount('C1', kind);
    expect(await screen.findByText('Time entry is locked')).toBeVisible();
    expect(screen.getByLabelText('Minutes spent')).toBeDisabled();
    expect(screen.getByLabelText('Hours spent')).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Finish' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Add lecture reflection' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Simulate recording watch' })).toBeVisible();
    fireEvent.change(screen.getByLabelText('Minutes spent'), { target: { value: '20' } });
    expect(screen.getByLabelText('Minutes spent')).toHaveValue('');
    expect(startTimeTracking).not.toHaveBeenCalled();
    expect(submitComponentProgress).not.toHaveBeenCalled();
    vi.mocked(fetchLearnerDetail).mockResolvedValue(detail());
    fireEvent.click(screen.getByRole('button', { name: 'Refresh availability' }));
    await waitFor(() => expect(screen.getByLabelText('Minutes spent')).toBeEnabled());
    await finish();
    await waitFor(() => expect(submitComponentProgress).toHaveBeenCalled());
    expect(vi.mocked(submitComponentProgress).mock.calls[0][3].timeTakenSeconds).toBe(1200);
  },
);

it('keeps saved lecture completion and reflection text viewable while additional time is locked', async () => {
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(true), components: [{ ...first,
    liveSessionAccess: { open: false, status: 'awaiting_recording', message: 'Waiting for this session recording.' },
  }] } as LearnerDetail);
  mount();
  expect(await screen.findByText('Time entry is locked')).toBeVisible();
  expect(screen.getByText(/Your completion for/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Manage reflection time' })).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'Record another attempt' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Add lecture reflection' }));
  expect(await screen.findByRole('heading', { name: 'What have you learnt from this activity?' })).toBeVisible();
  expect(screen.queryByRole('checkbox', { name: /Add.*time/i })).not.toBeInTheDocument();
  expect(startTimeTracking).not.toHaveBeenCalled();
});

it.each(['commercial', 'apprenticeship'])('completes an attended %s lecture and keeps reflection available without recording lecture time again', async kind => {
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(true), components: [{ ...first,
    reflectionRequired: true, liveSessionLearning: { attendance: 'present', attendedSeconds: 7200,
      attendedAt: '2026-10-22T13:00:00Z', status: 'completed', requirementsStatus: 'reflection-required' } }],
    componentProgress: [{ ...progress, completionEligible: true }],
  } as LearnerDetail);
  mount('C1', kind);
  const status = await screen.findByLabelText('Lecture attendance and completion');
  expect(status).toHaveTextContent('Attended');
  expect(status).toHaveTextContent('Completed');
  expect(status).toHaveTextContent('Reflection required');
  expect(status).toHaveTextContent('Attendance time: 2h');
  expect(screen.queryByLabelText('Minutes spent')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Finish' })).not.toBeInTheDocument();
  expect(startTimeTracking).not.toHaveBeenCalled();
  expect(submitComponentProgress).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Add lecture reflection' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Add lecture reflection' }));
  expect(await screen.findByRole('heading', { name: 'What have you learnt from this activity?' })).toBeVisible();
});

it.each(['commercial', 'apprenticeship'].flatMap(kind =>
  ['reading', 'video', 'assignment', 'live_session'].map(type => ({ kind, type })),
))('shows only the opened $type component mappings for a $kind learner', async ({ kind, type }) => {
  const mapped = { ...first, type, contentHtml: '<p>Synthetic lesson</p>',
    videoUrl: 'https://example.test/lesson.mp4', assignmentBrief: 'Synthetic assignment',
    ksbMappings: [
      { code: 'K1', description: 'Authored knowledge', classification: 'main', weight: 20 },
      { code: 'S2', description: null, classification: 'main', weight: 30 },
    ],
  };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [mapped,
    { ...second, ksbMappings: [{ code: 'K99', description: 'Other activity', weight: 10, classification: 'main' }] },
  ], ksbs: [
    { code: 'K1', description: 'Programme description', type: 'K', number: '1' },
    { code: 'S2', description: 'Programme skill description', type: 'S', number: '2' },
    { code: 'B99', description: 'Unmapped programme behaviour', type: 'B', number: '99' },
  ] } as LearnerDetail);
  mount('C1', kind);
  const panel = await screen.findByRole('region', { name: 'Mapped KSBs' });
  expect(within(panel).getAllByRole('listitem')).toHaveLength(2);
  expect(panel).toHaveTextContent('K1Authored knowledge');
  expect(panel).toHaveTextContent('S2Programme skill description');
  expect(panel).not.toHaveTextContent(/K99|B99|Programme description/);
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it('does not substitute programme KSBs when the activity has no mapping', async () => {
  mount();
  await screen.findByRole('heading', { name: 'Live Teams Session 1' });
  expect(screen.queryByRole('region', { name: 'Mapped KSBs' })).not.toBeInTheDocument();
});

const lectureDraft = (kind = 'apprenticeship') => ({
  id: 'R-LECTURE', status: 'draft', activityId: 'C1', activityType: 'session', learnerKind: kind, learnerId: '1',
  activityTitle: 'Synthetic lecture', learningReflection: 'Learning '.repeat(100), actualTimeHours: '2',
  applicationType: 'apply_now', applicationText: 'Use the learning in a project.',
  selectedBenefits: ['Improved quality'], benefitExplanation: 'Reduce errors in the project.',
  completedDuringPaidHours: 'yes', dateCompleted: '2026-10-22', otjhConfirmed: true, signedDeclaration: true,
} as StoredLearningReflectionSubmission);

it.each(['commercial', 'apprenticeship'])('keeps a confirmed %s reflection submitted through real read invalidation', async kind => {
  const reads = await vi.importActual<typeof import('@/api/learnerDetail')>('@/api/learnerDetail');
  const reflections = await vi.importActual<typeof import('@/api/reflectionSubmission')>('@/api/reflectionSubmission');
  clearAllCachedResources();
  let status = 'draft';
  const writes: Array<{ submissionMode?: string }> = [];
  const transport = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === '/learner_api/reflection/submissions/' && init?.method === 'POST') {
      const body = JSON.parse(String(init.body)) as { submissionMode?: string };
      writes.push(body);
      status = body.submissionMode === 'draft' ? 'draft' : 'submitted_for_tutor_review';
      return new Response(JSON.stringify({ id: 'R-LECTURE', status }), { status: 201 });
    }
    if (url.startsWith('/learner_api/learner-detail/')) return new Response(JSON.stringify({
      ...detail(true), id: '1', components: [first],
      componentMarkingStatus: status === 'draft' ? {} : { C1: { status } },
    }));
    throw new Error(`Unexpected synthetic request: ${url}`);
  });
  vi.stubGlobal('fetch', transport);
  vi.mocked(fetchLearnerDetail).mockImplementation(reads.fetchLearnerDetail);
  vi.mocked(saveLearningReflectionSubmission).mockImplementation(reflections.saveLearningReflectionSubmission);
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValue(lectureDraft(kind));
  try {
    mount('C1', kind);
    fireEvent.click(await screen.findByRole('button', { name: 'Add lecture reflection' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Review' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Review' }));
    fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
    await screen.findByText('Your lecture reflection was submitted for tutor review. Your attendance and recorded study time are unchanged.');
    expect(status).toBe('submitted_for_tutor_review');
    expect(writes).toHaveLength(1);
    expect(writes[0].submissionMode).toBe('submit');
    expect(transport.mock.calls.filter(([url]) => String(url).startsWith('/learner_api/learner-detail/')).length).toBeLessThanOrEqual(3);
    expect(screen.queryByText('Maximum call stack size exceeded')).not.toBeInTheDocument();
    expect(submitComponentProgress).not.toHaveBeenCalled();
    expect(submitVideoProgress).not.toHaveBeenCalled();
  } finally {
    cleanup(); clearAllCachedResources(); vi.unstubAllGlobals();
  }
});

it.each(['commercial', 'apprenticeship'])('refreshes the %s recording chip after saved watch evidence without resubmitting or remounting playback', async kind => {
  const recording = { ...first, type: 'recording_placeholder', recordingSeriesId: 'SERIES',
    recordingSessionNumber: 1, recordingDate: '2026-10-22' };
  const original = { ...detail(), components: [recording] } as LearnerDetail;
  vi.mocked(fetchLearnerDetail).mockResolvedValue(original);
  vi.mocked(readLearnerAttendanceMode).mockResolvedValue('lazy');
  await act(async () => { mount('C1', kind); });
  const player = await screen.findByRole('button', { name: 'Simulate recording watch' });
  expect(screen.queryByRole('button', { name: /back to training plan/i })).not.toBeInTheDocument();
  expect(screen.queryByText('Completed')).not.toBeInTheDocument();
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...original, componentProgress: [{ ...progress,
    timeTaken: null, reportedTime: '150 minutes', timeTrackingSource: 'verified_recording_watch' }] } as LearnerDetail);
  act(() => invalidateLearnerReads());
  await waitFor(() => expect(fetchLearnerDetail).toHaveBeenLastCalledWith(kind, '1', { componentId: 'C1', revalidate: true }));
  expect(await screen.findByText('Completed')).toBeVisible();
  expect(player.isConnected).toBe(true);
  expect(screen.getByRole('button', { name: 'Simulate recording watch' })).toBe(player);
  expect(fetchLearnerDetail).toHaveBeenLastCalledWith(kind, '1', { componentId: 'C1', revalidate: true });
  expect(submitComponentProgress).not.toHaveBeenCalled();
  expect(submitVideoProgress).not.toHaveBeenCalled();
});

it('keeps an unwatched recording incomplete when a watch report only saves partial progress', async () => {
  const original = { ...detail(), components: [{ ...first, type: 'recording_placeholder',
    recordingSeriesId: 'SERIES', recordingSessionNumber: 1, recordingDate: '2026-10-22' }] } as LearnerDetail;
  vi.mocked(fetchLearnerDetail).mockResolvedValue(original);
  await act(async () => { mount(); });
  const player = await screen.findByRole('button', { name: 'Simulate recording watch' });
  act(() => invalidateLearnerReads());
  await waitFor(() => expect(fetchLearnerDetail).toHaveBeenCalledTimes(2));
  expect(screen.queryByText('Completed')).not.toBeInTheDocument();
  expect(player.isConnected).toBe(true);
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it('keeps playback and the incomplete chip when its completion refresh fails, and shows the failure', async () => {
  const original = { ...detail(), components: [{ ...first, type: 'recording_placeholder',
    recordingSeriesId: 'SERIES', recordingSessionNumber: 1, recordingDate: '2026-10-22' }] } as LearnerDetail;
  vi.mocked(fetchLearnerDetail).mockResolvedValue(original);
  await act(async () => { mount(); });
  const player = await screen.findByRole('button', { name: 'Simulate recording watch' });
  vi.mocked(fetchLearnerDetail).mockRejectedValue(new Error('Synthetic refresh failure'));
  act(() => invalidateLearnerReads());
  expect(await screen.findByRole('alert')).toHaveTextContent('Lecture completion could not refresh.');
  expect(screen.queryByText('Completed')).not.toBeInTheDocument();
  expect(player.isConnected).toBe(true);
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it('keeps the latest recording completion when an older refresh finishes afterwards', async () => {
  const original = { ...detail(), components: [{ ...first, type: 'recording_placeholder',
    recordingSeriesId: 'SERIES', recordingSessionNumber: 1, recordingDate: '2026-10-22' }] } as LearnerDetail;
  vi.mocked(fetchLearnerDetail).mockResolvedValue(original);
  await act(async () => { mount(); });
  await screen.findByRole('button', { name: 'Simulate recording watch' });
  let finishOlder!: (value: LearnerDetail) => void;
  vi.mocked(fetchLearnerDetail).mockImplementationOnce(() => new Promise(resolve => { finishOlder = resolve; }))
    .mockResolvedValueOnce({ ...original, componentProgress: [{ ...progress, kind: 'component' as const, componentType: 'recording_placeholder', startedAt: null }] });
  act(() => invalidateLearnerReads());
  act(() => invalidateLearnerReads());
  expect(await screen.findByText('Completed')).toBeVisible();
  await act(async () => { finishOlder(original); });
  expect(screen.getByText('Completed')).toBeVisible();
});

it.each([
  ['commercial', false], ['commercial', true], ['apprenticeship', false], ['apprenticeship', true],
] as const)('offers an optional %s lecture reflection without repeating completion (completed: %s)', async (kind, done) => {
  const original = { ...detail(done), components: [first] } as LearnerDetail;
  const before = JSON.stringify(original);
  vi.mocked(fetchLearnerDetail).mockResolvedValue(original);
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValue(lectureDraft(kind));
  vi.mocked(saveLearningReflectionSubmission).mockImplementation(async payload => ({ id: 'R-LECTURE', status: payload.submissionMode === 'submit' ? 'submitted_for_tutor_review' : 'draft' }));
  mount('C1', kind);
  fireEvent.click(await screen.findByRole('button', { name: 'Add lecture reflection' }));
  const time = await screen.findByLabelText('Recorded session time (reference)');
  await waitFor(() => expect(time).toHaveValue(done ? '00:00:20' : 'Not recorded'));
  expect(time).toHaveAttribute('readonly');
  expect(screen.getByRole('checkbox', { name: 'Add more learning time for this reflection' }).hasAttribute('disabled')).toBe(!done);
  fireEvent.click(screen.getByRole('button', { name: 'Review' }));
  const submit = screen.getByRole('button', { name: 'Submit' });
  await waitFor(() => expect(submit).toBeEnabled());
  fireEvent.click(submit);
  await screen.findByText('Your lecture reflection was submitted for tutor review. Your attendance and recorded study time are unchanged.');
  expect(saveLearningReflectionSubmission).toHaveBeenCalledWith(expect.objectContaining({
    learnerKind: kind, learnerId: '1', activityType: 'session', activityId: 'C1', additionalReflectionSeconds: 0, submissionMode: 'submit',
  }));
  expect(submitComponentProgress).not.toHaveBeenCalled();
  expect(submitVideoProgress).not.toHaveBeenCalled();
  expect(JSON.stringify(original)).toBe(before);
  if (done) expect(screen.getByText('Completed')).toBeVisible();
  else expect(screen.queryByText('Completed')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Open lecture reflection' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'View saved reflection' })).toBeVisible();
});

it('keeps the lecture reflection open on save failure and retries without a progress write', async () => {
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(true), components: [first] } as LearnerDetail);
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValue(lectureDraft());
  vi.mocked(saveLearningReflectionSubmission).mockImplementation(async payload => {
    if (payload.submissionMode === 'submit') throw new Error('Synthetic save failure');
    return { id: 'R-LECTURE', status: 'draft' };
  });
  mount();
  fireEvent.click(await screen.findByRole('button', { name: 'Add lecture reflection' }));
  await screen.findByDisplayValue('00:00:20');
  fireEvent.click(screen.getByRole('button', { name: 'Review' }));
  fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
  expect(await screen.findByText('Synthetic save failure')).toBeVisible();
  expect(screen.queryByText(/Your lecture reflection was submitted for tutor review/)).not.toBeInTheDocument();
  expect(submitComponentProgress).not.toHaveBeenCalled();
  vi.mocked(saveLearningReflectionSubmission).mockResolvedValue({ id: 'R-LECTURE', status: 'submitted_for_tutor_review' });
  fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
  await screen.findByText(/Your lecture reflection was submitted for tutor review/);
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it('offers the same reflection action for a dated lecture recording', async () => {
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [{
    ...first, type: 'video', recordingSeriesId: 'SERIES-1', recordingSessionNumber: 1, recordingDate: '2026-10-22',
  }] } as LearnerDetail);
  mount();
  fireEvent.click(await screen.findByRole('button', { name: 'Add lecture reflection' }));
  expect(await screen.findByLabelText('Recorded session time (reference)')).toHaveAttribute('readonly');
  expect(submitVideoProgress).not.toHaveBeenCalled();
});

it.each(['commercial', 'apprenticeship'])('submits %s lecture reflection minutes through the atomic reflection save and refreshes the total', async kind => {
  const original = { ...detail(true), components: [first], componentProgress: [{ ...progress, timeTaken: '120:00' }] } as LearnerDetail;
  vi.mocked(fetchLearnerDetail).mockResolvedValue(original);
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValue(lectureDraft(kind));
  vi.mocked(saveLearningReflectionSubmission).mockImplementation(async payload => {
    if (payload.submissionMode !== 'submit') return { id: 'R-LECTURE', status: 'draft' };
    vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...original, componentProgress: [
      ...original.componentProgress, { ...progress, timeTaken: '30:00', submittedAt: '2026-11-10T12:00:00Z', retakeTimeChoice: 'add' },
    ] } as LearnerDetail);
    return { id: 'R-LECTURE', status: 'submitted_for_tutor_review', lectureReflectionTime: {
      seconds: 1800, progressEntryId: 10, addedAt: '2026-11-10T12:00:00Z', countedSeconds: 9000,
    } };
  });
  mount('C1', kind);
  fireEvent.click(await screen.findByRole('button', { name: 'Add lecture reflection' }));
  fireEvent.click(screen.getByRole('button', { name: 'OTJH' }));
  await waitFor(() => expect(screen.getByLabelText('Recorded session time (reference)')).toHaveValue('02:00:00'));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Add more learning time for this reflection' }));
  fireEvent.change(screen.getByLabelText('Additional reflection time (minutes)'), { target: { value: '30' } });
  fireEvent.click(screen.getByRole('button', { name: 'Review' }));
  fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm time' }));
  expect(await screen.findByText(/Its additional time is recorded/)).toBeVisible();
  expect(screen.getByText('· 02:30:00')).toBeVisible();
  expect(saveLearningReflectionSubmission).toHaveBeenCalledWith(expect.objectContaining({ additionalReflectionSeconds: 1800, submissionMode: 'submit' }));
  expect(submitComponentProgress).not.toHaveBeenCalled();
  expect(submitVideoProgress).not.toHaveBeenCalled();
});

it.each([
  ['commercial', true], ['apprenticeship', true],
  ['commercial', false], ['apprenticeship', false],
] as const)('reopens the saved %s reflection after submission (completed: %s) without submitting again', async (kind, done) => {
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(done), components: [{
    ...first, type: 'reading', component: 'Synthetic reading', contentHtml: '<p>Lesson content</p>',
  }], componentMarkingStatus: { C1: { status: 'submitted_for_tutor_review', feedback: null, reviewedBy: null, reviewedAt: null } } } as LearnerDetail);
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValue({
    id: 'R1', status: 'submitted_for_tutor_review', activityId: 'C1', activityType: 'reading', activityTitle: 'Synthetic reading',
    learnerKind: kind, learnerId: '1', learnerName: 'Synthetic learner', programmeName: 'Synthetic programme',
    moduleTitle: 'Marketing', weekTitle: 'Week 1', plannedOtjh: '1 hour',
    locked: false, reviewedBy: null, reviewedAt: null, submittedAt: '2026-10-01T09:00:00Z',
    learningReflection: 'My saved learning from the synthetic lesson.',
    applicationText: 'I will apply this in the next project.', coachFeedback: 'Discuss this example at our next review.',
    ksbCodes: ['K1'], ksbExplanations: { K1: 'Planning a project' },
    ksbWeights: { K1: 100 }, applicationType: 'plan', evidenceConsentConfirmed: true,
    completedDuringPaidHours: 'yes', otjhConfirmed: true, signedDeclaration: true, qualityScore: 100,
    confidenceBefore: { K1: 2 }, confidenceAfter: { K1: 4 },
    selectedBenefits: ['Improved quality'], benefitExplanation: 'Fewer errors in the project.',
    evidenceFiles: ['Synthetic evidence.pdf'], actualTimeHours: '0.5', dateCompleted: '2026-10-01',
  });
  mount('C1', kind);
  fireEvent.click(await screen.findByRole('button', { name: 'View saved reflection' }));
  expect(await screen.findByText('My saved learning from the synthetic lesson.')).toBeVisible();
  expect(screen.getByText('I will apply this in the next project.')).toBeVisible();
  expect(screen.getByText('Discuss this example at our next review.')).toBeVisible();
  expect(loadLearningReflectionSubmission).toHaveBeenCalledWith({
    learnerKind: kind, learnerId: '1', activityType: 'reading', activityId: 'C1',
  }, { revalidate: true });
  expect(within(screen.getByRole('region', { name: 'Saved reflection' })).queryByRole('textbox')).not.toBeInTheDocument();
  expect(saveLearningReflectionSubmission).not.toHaveBeenCalled();
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it.each([
  ['commercial', 'live', 'Required: Live attendance'],
  ['commercial', 'lazy', 'Required: Recording'],
  ['apprenticeship', 'live', 'Required: Live attendance'],
  ['apprenticeship', 'lazy', 'Required: Recording'],
] as const)('shows the active %s learner requirement (%s) in the heading and sidebar without completing the session', async (kind, mode, label) => {
  vi.mocked(readLearnerAttendanceMode).mockResolvedValue(mode);
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [
    { ...first, liveSessionUrl: 'https://example.invalid/live' }, second,
  ] } as LearnerDetail);
  mount('C1', kind);
  await waitFor(() => expect(screen.getAllByText(label).length).toBeGreaterThanOrEqual(2));
  expect(readLearnerAttendanceMode).toHaveBeenCalledWith(kind, '1', expect.any(AbortSignal), false);
  expect(screen.getByRole('link', { name: /Join live session/ })).toBeVisible();
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it.each([
  ['commercial', 'powerpoint', true], ['apprenticeship', 'powerpoint', true],
  ['commercial', 'video', true], ['apprenticeship', 'video', true],
  ['commercial', 'powerpoint', false], ['commercial', 'video', false],
] as const)('saves %s %s progress when rewards are unavailable (previously enabled: %s)', async (kind, type, rewardTracking) => {
  const savedSession = { sessionId: `unavailable-${kind}-${type}-${rewardTracking}`, trackingToken: 'retained-token',
    startedAt: '2026-10-01T09:00:00Z', countingMode: type === 'video' ? 'active_playback' as const : 'visible_page' as const,
    persistent: true, rewardTracking };
  const key = `learner_activity_timer:v2:${kind}:1:C1`;
  localStorage.setItem(key, JSON.stringify({ elapsedSeconds: 25, session: savedSession }));
  vi.spyOn(performance, 'now').mockReturnValue(0);
  vi.mocked(checkpointTimeTracking).mockResolvedValue({ ...savedSession, savedSeconds: 25 });
  const activity = { ...first, type, component: 'Synthetic lesson', reflectionRequired: type === 'powerpoint',
    ...(type === 'video' ? { videoUrl: 'https://example.test/lesson.mp4' } :
      { resourceUrl: '/learner_api/materials/slide.png', fileName: 'Slide.png' }) };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [activity] } as LearnerDetail);
  vi.mocked(submitComponentProgress).mockResolvedValue({ record: { ...progress, timeTaken: '00:25' } } as unknown as ComponentProgressResponse);
  vi.mocked(submitVideoProgress).mockResolvedValue({ record: { ...progress, kind: 'video', timeTaken: '00:25' } } as unknown as VideoProgressResponse);
  const request = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response(JSON.stringify({
    code: 'rewards_not_enabled', error: 'Study time could not be confirmed. rewards not enabled.',
  }), { status: 409, headers: { 'Content-Type': 'application/json' } }));
  mount('C1', kind);
  await screen.findByRole('timer', { name: 'Time on this activity: 00 hours, 00 minutes, 25 seconds' });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: type === 'video' ? 'Confirm' : 'No, finish without reflection' }));
  expect(await screen.findByText('Your time and progress were saved. Study-time points are not enabled for this activity.')).toBeVisible();
  expect(type === 'video' ? submitVideoProgress : submitComponentProgress).toHaveBeenCalledWith('C1', kind, '1', expect.objectContaining({
    timeTakenSeconds: 25, trackingToken: 'retained-token', timeEntrySource: 'timer',
  }));
  expect(localStorage.getItem(key)).toBeNull();
  expect(localStorage.getItem('kbc-reward-intervals:v1:' + savedSession.sessionId)).toBeNull();
  expect(request.mock.calls.filter(([url]) => String(url) === '/learner_api/time-tracking/observations/')).toHaveLength(rewardTracking ? 1 : 0);
});

it('retains the activity draft and shows no success notice if progress saving fails after rewards are disabled', async () => {
  const savedSession = { sessionId: 'retry-disabled', trackingToken: 'retained-token', startedAt: '2026-10-01T09:00:00Z',
    countingMode: 'visible_page' as const, persistent: true, rewardTracking: true };
  const key = 'learner_activity_timer:v2:commercial:1:C1';
  localStorage.setItem(key, JSON.stringify({ elapsedSeconds: 25, session: savedSession }));
  vi.spyOn(performance, 'now').mockReturnValue(0);
  vi.mocked(checkpointTimeTracking).mockResolvedValue({ ...savedSession, savedSeconds: 25 });
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [{ ...first, type: 'powerpoint',
    reflectionRequired: true, resourceUrl: '/learner_api/materials/slide.png', fileName: 'Slide.png' }] } as LearnerDetail);
  vi.mocked(submitComponentProgress).mockRejectedValueOnce(new Error('Progress could not be saved.'));
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response(JSON.stringify({ code: 'rewards_not_enabled' }), { status: 409 }));
  mount('C1', 'commercial');
  await screen.findByRole('timer', { name: 'Time on this activity: 00 hours, 00 minutes, 25 seconds' });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: 'No, finish without reflection' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Progress could not be saved.');
  expect(screen.queryByText(/Your time and progress were saved/)).not.toBeInTheDocument();
  expect(JSON.parse(localStorage.getItem(key)!)).toMatchObject({ elapsedSeconds: 25, session: savedSession });
  expect(JSON.parse(localStorage.getItem('kbc-reward-intervals:v1:' + savedSession.sessionId)!).inFlight).not.toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'No, finish without reflection' }));
  expect(await screen.findByText('Your time and progress were saved. Study-time points are not enabled for this activity.')).toBeVisible();
  expect(vi.mocked(submitComponentProgress).mock.calls[1]).toEqual(vi.mocked(submitComponentProgress).mock.calls[0]);
  expect(localStorage.getItem(key)).toBeNull();
});

it.each(['commercial', 'apprenticeship'])('shows allocated study time in the %s activity heading separately from session duration', async kind => {
  mount('C1', kind);
  const heading = await screen.findByRole('heading', { name: 'Live Teams Session 1' });
  expect(heading.parentElement).toHaveTextContent('Required');
  expect(heading.parentElement).toHaveTextContent('Planned time: 2h 30m');
  expect(heading.parentElement).toHaveTextContent('60 min');
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it.each(['commercial', 'apprenticeship'])('opens the %s assignment when an ancillary summary request times out', async kind => {
  programmeRead.loadError = 'Loading is taking longer than expected. Please try again.';
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [
    { ...first, type: 'assignment', component: 'Assignment instructions', assignmentBrief: 'Prepare your assignment.' },
  ] } as LearnerDetail);
  mount('C1', kind);
  expect(await screen.findByRole('button', { name: 'Submit synthetic assignment' })).toBeEnabled();
  expect(fetchLearnerDetail).toHaveBeenCalledWith(kind, '1', { componentId: 'C1' });
  expect(screen.queryByText(programmeRead.loadError)).toBeNull();
});

it.each(['commercial', 'apprenticeship'])('retries a failed %s activity read without reloading the browser', async kind => {
  const assignment = { ...detail(), components: [
    { ...first, type: 'assignment', component: 'Assignment instructions', assignmentBrief: 'Prepare your assignment.' },
  ] } as LearnerDetail;
  vi.mocked(fetchLearnerDetail)
    .mockRejectedValueOnce(new Error('Loading is taking longer than expected. Please try again.'))
    .mockResolvedValueOnce(assignment);
  mount('C1', kind);
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not load this learning activity');
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('button', { name: 'Submit synthetic assignment' })).toBeEnabled();
  expect(fetchLearnerDetail).toHaveBeenCalledTimes(2);
  expect(fetchLearnerDetail).toHaveBeenLastCalledWith(kind, '1', { componentId: 'C1', revalidate: true });
});

it.each(['commercial', 'apprenticeship'])('counts reading time only after the PDF page renders for %s learners', async kind => {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
  let now = 0;
  vi.spyOn(performance, 'now').mockImplementation(() => now);
  let resolveFile!: (response: Response) => void;
  const pendingFile = new Promise<Response>(resolve => { resolveFile = resolve; });
  const request = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => (await pendingFile).clone());
  let finishRender!: () => void;
  const rendered = new Promise<void>(resolve => { finishRender = resolve; });
  const renderPage = vi.fn(() => ({ promise: rendered, cancel: vi.fn() }));
  readingPdf.getPage.mockResolvedValue({ getViewport: () => ({ width: 800, height: 1000 }), render: renderPage });
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ clearRect: vi.fn() } as unknown as CanvasRenderingContext2D);
  const reading = { ...first, type: 'reading', component: 'Reading', resourceUrl: '/curriculum_api/curriculum/uploads/sample.pdf', fileName: 'sample.pdf' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reading] } as unknown as LearnerDetail);
  mount('C1', kind);
  await screen.findByRole('timer');
  await waitFor(() => expect(request).toHaveBeenCalled());
  now = 30000;
  await act(async () => resolveFile(new Response(new Uint8Array([1]), { status: 200 })));
  await waitFor(() => expect(renderPage).toHaveBeenCalled());
  now = 60000;
  expect(screen.getByRole('timer')).toHaveAccessibleName('Time on this activity: 00 hours, 00 minutes, 00 seconds');
  await act(async () => finishRender());
  now = 62000;
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', kind, '1', expect.objectContaining({ timeTakenSeconds: 2 })));
});

it('does not count a failed reading preview as reading time', async () => {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
  let now = 0;
  vi.spyOn(performance, 'now').mockImplementation(() => now);
  const request = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response('', { status: 404 }));
  const reading = { ...first, type: 'reading', component: 'Reading', resourceUrl: '/curriculum_api/curriculum/uploads/sample.pdf' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reading] } as unknown as LearnerDetail);
  const { unmount } = mount();
  await screen.findByText('This file could not be found on the server. Please let your coach or the curriculum team know.');
  expect(request).toHaveBeenCalledWith(expect.stringContaining('sample.pdf'), expect.anything());
  now = 60000;
  unmount();
  const saved = JSON.parse(localStorage.getItem('learner_activity_timer:v2:apprenticeship:1:C1')!);
  expect(saved.elapsedSeconds).toBe(0);
});

it.each(['commercial', 'apprenticeship'])('passes every instruction file to the %s assignment without including another activity', async kind => {
  const files = ['brief', 'guidance'].map(name => ({ url: `/curriculum_api/curriculum/uploads/${name}.pdf`, fileName: `${name}.pdf`, contentType: 'application/pdf', size: 10 }));
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [
    { ...first, type: 'assignment', component: 'Assignment instructions', assignmentBrief: 'Read both PDFs.', resourceUrl: files[0].url, fileName: files[0].fileName, files },
    { ...second, type: 'assignment', resourceUrl: '/unrelated.pdf', files: [{ ...files[0], url: '/unrelated.pdf', fileName: 'unrelated.pdf' }] },
  ] } as LearnerDetail);
  mount('C1', kind);
  const instructions = await screen.findAllByTestId('assignment-instruction');
  expect(instructions.map(file => file.getAttribute('data-url'))).toEqual(files.map(file => file.url));
  expect(screen.queryByText('unrelated.pdf')).toBeNull();
});

it.each(['commercial', 'apprenticeship'])('submits %s assignment input hours separately from planned hours and the page timer', async kind => {
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [
    { ...first, type: 'assignment', component: 'Assignment', expectedOtjh: 2 },
  ] } as LearnerDetail);
  mount('C1', kind);
  await waitFor(() => expect(startTimeTracking).toHaveBeenCalled());
  fireEvent.click(await screen.findByRole('button', { name: 'Submit synthetic assignment' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', kind, '1', expect.objectContaining({
    timeTakenSeconds: 3600, timeEntrySource: 'input', reportedTime: '60 minutes', plannedOtjh: '2h',
  })));
});

it.each(['commercial', 'apprenticeship'] as const)('embeds the existing %s assignment submission in Studio with unchanged progress payload', async kind => {
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [
    { ...first, type: 'assignment', component: 'Assignment', expectedOtjh: 2 },
  ] } as LearnerDetail);
  render(<MemoryRouter initialEntries={['/studio/assignments/C1']}>
    <ComponentViewPage studio={{ kind, id: '1', componentId: 'C1', readOnly: false, backHref: '/studio/assignments' }} />
  </MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: 'Submit synthetic assignment' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', kind, '1', expect.objectContaining({
    timeTakenSeconds: 3600, timeEntrySource: 'input', reportedTime: '60 minutes', plannedOtjh: '2h',
  })));
  expect(screen.queryByRole('main')).toBeNull(); // Tab View shell is omitted only for this opt-in.
});

it('keeps the embedded Studio assignment read-only for staff', async () => {
  session.account.role = 'staff';
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [{ ...first, type: 'assignment' }] } as LearnerDetail);
  render(<MemoryRouter><ComponentViewPage studio={{ kind: 'commercial', id: '1', componentId: 'C1', readOnly: true, backHref: '/studio/assignments' }} /></MemoryRouter>);
  await screen.findByText(/complete their own training-plan activities/);
  expect(screen.queryByRole('button', { name: 'Submit synthetic assignment' })).toBeNull();
  expect(startTimeTracking).not.toHaveBeenCalled();
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it('keeps direct audio tied to real playback events', () => {
  const onPlayingChange = vi.fn();
  const onEnded = vi.fn();
  render(<ComponentBody
    component={{ ...first, type: 'audio', audioUrl: 'https://example.test/podcast.mp3' } as never}
    contentKind="audio"
    parsed={null}
    title="Podcast"
    onDuration={vi.fn()}
    onProgress={vi.fn()}
    onPlayingChange={onPlayingChange}
    onEnded={onEnded}
    onUnsupported={vi.fn()}
  />);

  const audio = document.querySelector('audio')!;
  fireEvent.play(audio);
  expect(onPlayingChange).not.toHaveBeenCalled();
  fireEvent.playing(audio);
  expect(onPlayingChange).toHaveBeenLastCalledWith(true);
  fireEvent.waiting(audio);
  expect(onPlayingChange).toHaveBeenLastCalledWith(false);
  fireEvent.playing(audio);
  expect(onPlayingChange).toHaveBeenLastCalledWith(true);
  fireEvent.seeking(audio);
  expect(onPlayingChange).toHaveBeenLastCalledWith(false);
  fireEvent.pause(audio);
  expect(onPlayingChange).toHaveBeenLastCalledWith(false);
  fireEvent.ended(audio);
  expect(onPlayingChange).toHaveBeenLastCalledWith(false);
  expect(onEnded).toHaveBeenCalledOnce();
});

it('waits for Finish before offering reflection after media playback ends', async () => {
  const audio = {
    ...first,
    componentId: 'A1',
    component: 'Podcast',
    type: 'audio',
    audioUrl: 'https://example.test/podcast.mp3',
    reflectionRequired: true,
  };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [audio] } as unknown as LearnerDetail);

  mount('A1');

  await waitFor(() => expect(document.querySelector('audio')).toBeInTheDocument());
  fireEvent.ended(document.querySelector('audio')!);

  expect(screen.queryByRole('dialog', { name: 'Do you want to complete a reflection?' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  expect(await screen.findByRole('dialog', { name: 'Do you want to complete a reflection?' })).toBeVisible();
});

it('opens a scheduled live session when generic content availability is false and keeps the legacy completion controls', async () => {
  const live = { ...liveComponent('C1', 'W1', '2099-10-22'), contentAvailable: false, sessionDateTimeUtc: '2099-10-22T11:00:00Z',
    liveSessionUrl: 'https://teams.example/join', teamsLiveSessionId: 'LIVE-1', teamsSessionNumber: 1 };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [live] } as unknown as LearnerDetail);
  mount();

  expect(await screen.findByText('Microsoft Teams live session')).toBeVisible();
  expect(screen.getByText('Scheduled')).toBeVisible();
  expect(screen.getByRole('link', { name: /Join live session/ })).toHaveAttribute(
    'href', '/learner_api/session-results/apprenticeship/1/LIVE-1/sessions/1/join/',
  );
  expect(screen.getByLabelText('Minutes spent')).toBeInTheDocument();
  expect(screen.getByText('Upload evidence')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Finish' })).toBeEnabled();
  await waitFor(() => expect(startTimeTracking).toHaveBeenCalledWith('component', 'C1', 'apprenticeship', '1', 'visible_page'));
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it.each(['video', 'live_session'])('opens a dated recorded %s event without a placeholder video URL', async type => {
  const event = { ...empty, type, componentId: 'EVENT', component: 'Recorded Event',
    ...(type === 'live_session' ? { sessionDate: '2026-10-02' } : {}),
    recordingSeriesId: 'LIVE-1', recordingSessionNumber: 3, recordingDate: '2026-10-02' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [event] } as LearnerDetail);
  mount('EVENT');
  const recording = await screen.findByRole('button', { name: 'Simulate recording watch' });
  expect(recording).toHaveAttribute('data-recording-date', '2026-10-02');
  expect(recording).toHaveAttribute('data-recordings-only', 'true');
  expect(screen.queryByText('This video has no playable URL yet.')).not.toBeInTheDocument();
});

it('limits live-session recordings to the component date when no separate recording date is set', async () => {
  const live = { ...liveComponent('C1', 'W1', '2026-10-28'), teamsLiveSessionId: 'SERIES', teamsSessionNumber: 1 };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [live] } as LearnerDetail);
  mount('C1');
  expect(await screen.findByRole('button', { name: 'Simulate recording watch' })).toHaveAttribute('data-recording-date', '2026-10-28');
});

it('shows the existing unscheduled live-session interface with the legacy completion controls', async () => {
  const unscheduled = { ...liveComponent('C1', 'W1', ''), contentAvailable: false, sessionDate: undefined, sessionTime: undefined };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [unscheduled] } as unknown as LearnerDetail);
  mount();

  expect(await screen.findAllByText('Not scheduled yet')).not.toHaveLength(0);
  expect(screen.getByText('Contact your tutor if you expect a meeting link here.')).toBeVisible();
  expect(screen.getByLabelText('Minutes spent')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Finish' })).toBeEnabled();
  await waitFor(() => expect(startTimeTracking).toHaveBeenCalledWith('component', 'C1', 'apprenticeship', '1', 'visible_page'));
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it.each(['commercial', 'apprenticeship'])('completes a live session with the existing manual-time workflow for %s learners', async kind => {
  const live = { ...liveComponent('C1', 'W1', '2026-10-22'), teamsLiveSessionId: 'LIVE-1', teamsSessionNumber: 1 };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [live] } as unknown as LearnerDetail);
  mount('C1', kind);

  fireEvent.change(await screen.findByLabelText('Minutes spent'), { target: { value: '5' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm time' }));

  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', kind, '1', expect.objectContaining({
    componentType: 'live_session',
    timeTakenSeconds: 300,
    timeEntrySource: 'input',
  })));
});

it.each([
  { kind: 'commercial', reflectionRequired: false },
  { kind: 'commercial', reflectionRequired: true },
  { kind: 'apprenticeship', reflectionRequired: false },
  { kind: 'apprenticeship', reflectionRequired: true },
])('keeps previous live-session time when cancelling a time decision for $kind (reflection: $reflectionRequired)', async ({ kind, reflectionRequired }) => {
  vi.mocked(fetchLearnerDetail).mockResolvedValue({
    ...detail(true), components: [{ ...first, reflectionRequired }],
  } as unknown as LearnerDetail);
  mount('C1', kind);
  fireEvent.click(await screen.findByRole('button', { name: 'Record another attempt' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByRole('button', { name: 'Continue' })).toBeDisabled();
  expect(dialog).toHaveTextContent('00:00:20');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('00:00:20');
  expect(submitComponentProgress).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'Record another attempt' }));
  const nextAttempt = await screen.findByRole('dialog');
  expect(within(nextAttempt).getAllByRole('radio').every(radio => !(radio as HTMLInputElement).checked)).toBe(true);
  expect(within(nextAttempt).getByRole('button', { name: 'Continue' })).toBeDisabled();
});

it.each(['commercial', 'apprenticeship'])('hides retakes after verified Teams attendance for %s Live Teams sessions', async kind => {
  const attended = { ...first, attendanceCompleted: true };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({
    ...detail(true), components: [attended, empty, second],
  } as unknown as LearnerDetail);
  mount('C1', kind);
  expect(await screen.findByText('Completed')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Record another attempt' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Manage reflection time' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'Add lecture reflection' })).toBeVisible();
});

it.each(['commercial', 'apprenticeship'])('limits Live Session retakes using credited time for %s learners', async kind => {
  const cases = [
    { type: 'live_session', time: { timeTaken: '02:29:59' }, hidden: false },
    { type: 'live_session', time: { timeTaken: null, reportedTime: '150 minutes', timeTrackingSource: 'verified_recording_watch' }, hidden: true },
    { type: 'live_session', time: { timeTaken: '150:00' }, hidden: true },
    { type: 'live_session', time: { claimedSeconds: 9000, timeTrackingSource: 'signed:input' }, hidden: true },
    { type: 'live_session', time: { timeTaken: '03:00:00' }, hidden: true },
    { type: 'reading', time: { timeTaken: '02:30:00' }, hidden: false },
  ];
  for (const { type, time, hidden } of cases) {
    vi.mocked(fetchLearnerDetail).mockResolvedValue({
      ...detail(true), components: [{ ...first, type, contentHtml: '<p>Synthetic learning material</p>' }],
      componentProgress: [{ ...progress, ...time }],
    } as unknown as LearnerDetail);
    mount('C1', kind);
    expect(await screen.findByText('Completed')).toBeVisible();
    const retake = screen.queryByRole('button', { name: 'Record another attempt' });
    if (hidden) expect(retake).not.toBeInTheDocument();
    else expect(retake).toBeVisible();
    if (type === 'live_session') {
      expect(screen.getByRole('button', { name: 'Manage reflection time' })).toBeVisible();
      expect(screen.getByRole('button', { name: 'Add lecture reflection' })).toBeVisible();
    }
    expect(submitComponentProgress).not.toHaveBeenCalled();
    cleanup();
  }
});

it.each(['commercial', 'apprenticeship'])('preserves legacy fixed Live Session credit after reopening for %s', async kind => {
  vi.mocked(readLearnerAttendanceMode).mockResolvedValue('lazy');
  const credited = { ...detail(true), componentProgress: [{ ...progress,
    componentType: 'live_session', reportedTime: '150 minutes', timeTaken: null,
    claimedSeconds: null, timeTrackingSource: 'completed_live_session', retakeTimeChoice: 'correct',
  }] } as unknown as LearnerDetail;
  vi.mocked(fetchLearnerDetail).mockResolvedValueOnce(detail()).mockResolvedValue(credited);
  vi.mocked(submitComponentProgress).mockResolvedValue({ record: { ...progress,
    timeTaken: '120:00', countedSeconds: 7200,
  } } as unknown as ComponentProgressResponse);
  const view = mount('C1', kind);
  await finish();
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('02:30:00'));
  expect(screen.queryByRole('button', { name: 'Record another attempt' })).not.toBeInTheDocument();
  expect(submitComponentProgress).toHaveBeenCalledTimes(1);
  view.unmount();
  mount('C1', kind);
  expect(await screen.findByText('Completed')).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent('02:30:00');
  expect(screen.queryByRole('button', { name: 'Record another attempt' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Manage reflection time' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'Add lecture reflection' })).toBeVisible();
});

it.each(['commercial', 'apprenticeship'])('keeps one input hour after finishing and reopening an absent %s Live Session', async kind => {
  const saved = { ...progress, componentType: 'live_session', reportedTime: '60 minutes',
    timeTaken: '60:00', claimedSeconds: 3600, countedSeconds: 3600,
    timeTrackingSource: 'signed_session_capped_visible_page:input',
  };
  const absent = { ...detail(), components: [{ ...first, attendanceCompleted: false }, empty, second] };
  vi.mocked(fetchLearnerDetail).mockResolvedValueOnce(absent).mockResolvedValue({
    ...absent, componentProgress: [saved],
  } as unknown as LearnerDetail);
  vi.mocked(submitComponentProgress).mockResolvedValue({ record: saved } as unknown as ComponentProgressResponse);
  const view = mount('C1', kind);
  fireEvent.change(await screen.findByLabelText('Hours spent'), { target: { value: '1' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm time' }));
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('01:00:00'));
  expect(submitComponentProgress).toHaveBeenCalledExactlyOnceWith('C1', kind, '1', expect.objectContaining({
    timeTakenSeconds: 3600, timeEntrySource: 'input', reportedTime: '60 minutes',
  }));
  view.unmount();
  mount('C1', kind);
  expect(await screen.findByText('Completed')).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent('01:00:00');
  expect(screen.getByRole('button', { name: 'Record another attempt' })).toBeVisible();
  expect(submitComponentProgress).toHaveBeenCalledTimes(1);
});

it('keeps an inaccessible live session behind the existing access gate', async () => {
  session.accessOpen = false;
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [{ ...liveComponent('C1', 'W1', '2026-10-22'), contentAvailable: false }] } as unknown as LearnerDetail);
  mount();

  expect(await screen.findByRole('alert')).toHaveTextContent('Learning components are currently closed');
  expect(screen.queryByText('Microsoft Teams live session')).not.toBeInTheDocument();
  expect(startTimeTracking).not.toHaveBeenCalled();
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it('retains live-session time on cancelling the prompt and restores keyboard focus', async () => {
  mount();
  const finishButton = await screen.findByRole('button', { name: 'Finish' });
  fireEvent.change(screen.getByLabelText('Minutes spent'), { target: { value: '0' } });
  finishButton.focus();
  fireEvent.click(finishButton);
  const dialog = await screen.findByRole('dialog', { name: /Confirm .* completion/ });
  const minutes = within(dialog).getByLabelText('Minutes spent');
  fireEvent.change(minutes, { target: { value: '5' } });
  fireEvent.keyDown(minutes, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.getByLabelText('Minutes spent')).toHaveValue('05');
  expect(finishButton).toHaveFocus();
  expect(submitComponentProgress).not.toHaveBeenCalled();
  fireEvent.click(finishButton);
  expect(within(await screen.findByRole('dialog')).getByLabelText('Minutes spent')).toHaveValue('05');
});

it('connects the content Upload evidence control to a mounted file input', async () => {
  const reading = { ...first, type: 'reading', component: 'Reading', content: '<p>Learning material</p>', description: 'Learning material' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reading] } as unknown as LearnerDetail);

  mount();

  const trigger = await screen.findByText('Upload evidence');
  const inputId = trigger.closest('label')?.htmlFor;
  expect(inputId).toBeTruthy();
  expect(document.getElementById(inputId!)).toBeInstanceOf(HTMLInputElement);
  expect(document.getElementById(inputId!)).not.toBeDisabled();
});

it.each([false, undefined])('offers reading downloads when downloadAllowed is %s', async (downloadAllowed) => {
  const reading = { ...first, type: 'reading', component: 'Reading',
    resourceUrl: '/learner_api/materials/reading.png', fileName: 'Reading material.png', downloadAllowed };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reading] } as unknown as LearnerDetail);
  mount();
  const download = await screen.findByRole('link', { name: 'Download original file' });
  expect(download).toHaveAttribute('href', reading.resourceUrl);
  expect(download).toHaveAttribute('download', reading.fileName);
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it('does not offer a reading file download without an attachment', async () => {
  const reading = { ...first, type: 'reading', component: 'Reading', contentHtml: '<p>Reading text without an attachment.</p>' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reading] } as unknown as LearnerDetail);
  mount();
  await screen.findByText('Read the material, then finish and reflect below.');
  expect(screen.queryByRole('link', { name: 'Download original file' })).not.toBeInTheDocument();
});

it('keeps slide deck downloads subject to the author setting', async () => {
  const slides = { ...first, type: 'powerpoint', component: 'Slides',
    resourceUrl: '/learner_api/materials/slide.png', fileName: 'Slide.png', downloadAllowed: false };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [slides] } as unknown as LearnerDetail);
  mount();
  await screen.findByText('Review the slide deck, then finish and reflect below.');
  expect(screen.queryByRole('link', { name: 'Download deck' })).not.toBeInTheDocument();
});

it('studies out of hours with no warning, no checkbox and no blocked Finish', async () => {
  session.outsideWorkingHours = true;
  session.holidayCalendarReady = false;   // the calendar no longer gates learning
  mount();
  fireEvent.change(await screen.findByLabelText('Minutes spent'), { target: { value: '20' } });
  expect(screen.queryByRole('checkbox', { name: /inside UK working hours/ })).not.toBeInTheDocument();
  expect(screen.queryByText(/outside UK working hours/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/holiday calendar/i)).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Finish' })).toBeEnabled();
});

it('submits without any working-hours declaration', async () => {
  session.outsideWorkingHours = false;
  mount();
  await finish();
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', 'apprenticeship', '1', expect.objectContaining({ declaredCompletedAt: null })));
  expect(vi.mocked(submitComponentProgress).mock.calls[0][3]).not.toHaveProperty('insideWorkingHoursConfirmed');
});

it('lets the learner open the existing reflection form when reflection is configured', async () => {
  session.outsideWorkingHours = false;
  const reflected = { ...first, reflectionRequired: true };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reflected] } as unknown as LearnerDetail);
  mount();
  fireEvent.change(await screen.findByLabelText('Minutes spent'), { target: { value: '20' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));

  const choiceDialog = await screen.findByRole('dialog', { name: 'Do you want to complete a reflection?' });
  expect(choiceDialog).toBeVisible();
  expect(choiceDialog.parentElement).toHaveClass('fixed', 'inset-0', 'z-[100]');
  expect(choiceDialog.previousElementSibling).toHaveClass('absolute', 'inset-0', 'bg-black/40', 'backdrop-blur-[3px]');
  fireEvent.click(screen.getByRole('button', { name: 'Yes, add reflection' }));
  expect(await screen.findByText('My Learning Evidence and Reflection')).toBeVisible();
  expect(screen.queryByText('Before we finish…')).not.toBeInTheDocument();
  expect(screen.getByTestId('location')).toHaveTextContent('/C1');
  fireEvent.click(screen.getByRole('button', { name: 'Close reflection' }));
  expect(screen.queryByText('My Learning Evidence and Reflection')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Finish' })).toBeVisible();
  expect(screen.getByTestId('location')).toHaveTextContent('/C1');
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it('lets the learner finish configured reflection content without a reflection', async () => {
  session.outsideWorkingHours = false;
  const reflected = { ...first, reflectionRequired: true };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reflected, second] } as unknown as LearnerDetail);
  mount();
  fireEvent.change(await screen.findByLabelText('Minutes spent'), { target: { value: '20' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: 'No, finish without reflection' }));
  expect(submitComponentProgress).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm time' }));

  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith(
    'C1', 'apprenticeship', '1', expect.objectContaining({ feedback: '', ksbs: [], skipReflection: true }),
  ));
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Completed'));
  expect(screen.getByTestId('location')).toHaveTextContent('/C1');
  expect(screen.queryByRole('button', { name: 'Confirm' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Next activity:/ }));
  expect(screen.getByTestId('location')).toHaveTextContent('/C2');
});

it('returns to manual time when editing a skipped-reflection completion', async () => {
  session.outsideWorkingHours = false;
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [{ ...first, reflectionRequired: true }] } as unknown as LearnerDetail);
  mount();
  fireEvent.change(await screen.findByLabelText('Hours spent'), { target: { value: '49' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: 'No, finish without reflection' }));
  expect(await screen.findByRole('alertdialog')).toHaveTextContent('cannot exceed 8 hours');
  fireEvent.click(screen.getByRole('button', { name: 'Edit time and try again' }));
  await waitFor(() => expect(screen.getByLabelText('Hours spent')).toHaveFocus());
  expect(submitComponentProgress).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('Hours spent'), { target: { value: '4' } });
  fireEvent.change(screen.getByLabelText('Minutes spent'), { target: { value: '54' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: 'No, finish without reflection' }));
  expect(await screen.findByRole('alertdialog')).toHaveTextContent('4 hours and 54 minutes');
  fireEvent.click(screen.getByRole('button', { name: 'Confirm time' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledExactlyOnceWith('C1', 'apprenticeship', '1',
    expect.objectContaining({ timeTakenSeconds: 17640, timeEntrySource: 'input', skipReflection: true })));
});

it('keeps reflection optional for tutor-validated activities', async () => {
  session.outsideWorkingHours = false;
  const validated = { ...first, reflectionRequired: true, tutorValidationRequired: true };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [validated] } as unknown as LearnerDetail);
  mount();
  fireEvent.change(await screen.findByLabelText('Minutes spent'), { target: { value: '20' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));

  expect(await screen.findByRole('dialog', { name: 'Do you want to complete a reflection?' })).toBeVisible();
  expect(screen.queryByText('My Learning Evidence and Reflection')).not.toBeInTheDocument();
});

it('cancels the reflection choice without completing or navigating', async () => {
  session.outsideWorkingHours = false;
  const reflected = { ...first, reflectionRequired: true };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reflected] } as unknown as LearnerDetail);
  mount();
  fireEvent.change(await screen.findByLabelText('Minutes spent'), { target: { value: '20' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));

  expect(screen.queryByRole('dialog', { name: 'Do you want to complete a reflection?' })).not.toBeInTheDocument();
  expect(submitComponentProgress).not.toHaveBeenCalled();
  expect(screen.getByTestId('location')).toHaveTextContent('/C1');
});

it('guards a double No click from creating duplicate completion requests', async () => {
  session.outsideWorkingHours = false;
  const reflected = { ...first, reflectionRequired: true };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reflected] } as unknown as LearnerDetail);
  let resolveCompletion: ((value: Awaited<ReturnType<typeof submitComponentProgress>>) => void) | undefined;
  vi.mocked(submitComponentProgress).mockImplementationOnce(() => new Promise((resolve) => { resolveCompletion = resolve; }));
  mount();
  fireEvent.change(await screen.findByLabelText('Minutes spent'), { target: { value: '20' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  const noButton = await screen.findByRole('button', { name: 'No, finish without reflection' });
  fireEvent.click(noButton);
  fireEvent.click(noButton);
  expect(submitComponentProgress).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm time' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledTimes(1));
  resolveCompletion?.({ record: { componentId: 'C1', timeTaken: '00:20' } } as Awaited<ReturnType<typeof submitComponentProgress>>);
});

async function openReadingConfirmation(kind = 'apprenticeship') {
  const reading = { ...first, type: 'reading', component: 'Reading', content: '<p>Learning material</p>', description: 'Learning material' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reading] } as unknown as LearnerDetail);
  mount('C1', kind);
  fireEvent.click(await screen.findByRole('button', { name: 'Finish' }));
  await screen.findByRole('button', { name: 'Confirm' });
}

it.each(['commercial', 'apprenticeship'])('lets a %s learner correct 30 hours to 30 minutes before saving', async kind => {
  await openReadingConfirmation(kind);
  fireEvent.click(screen.getByRole('button', { name: /Input \(hours \/ minutes\)/ }));
  expect(within(screen.getByRole('dialog')).getByLabelText('Hours spent')).toHaveAccessibleDescription('For 30 minutes: enter 0 in Hours and 30 in Minutes.');
  expect(within(screen.getByRole('dialog')).getByLabelText('Minutes spent')).toHaveAccessibleDescription('For 30 minutes: enter 0 in Hours and 30 in Minutes.');
  fireEvent.change(within(screen.getByRole('dialog')).getByLabelText('Hours spent'), { target: { value: '30' } });
  expect(within(screen.getByRole('dialog')).getByText('Selected time: 30 hours and 0 minutes.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));

  const review = screen.getByRole('dialog', { name: 'Confirm reading completion?' });
  expect(within(review).getByRole('alert')).toHaveTextContent('cannot exceed 8 hours');
  expect(submitComponentProgress).not.toHaveBeenCalled();
  const edit = within(review).getByRole('button', { name: 'Edit entered time' });
  fireEvent.click(edit);

  const dialog = screen.getByRole('dialog', { name: 'Confirm reading completion?' });
  expect(within(dialog).getByLabelText('Hours spent')).toHaveValue('30');
  await waitFor(() => expect(within(dialog).getByLabelText('Hours spent')).toHaveFocus());
  fireEvent.change(within(dialog).getByLabelText('Hours spent'), { target: { value: '0' } });
  fireEvent.change(within(dialog).getByLabelText('Minutes spent'), { target: { value: '30' } });
  expect(within(dialog).getByText('Selected time: 0 hours and 30 minutes.')).toBeVisible();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }));

  expect(screen.getByRole('alertdialog')).toHaveAccessibleDescription(/You entered 0 hours and 30 minutes/);
  expect(submitComponentProgress).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Confirm time' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', kind, '1', expect.objectContaining({
    timeTakenSeconds: 1800, timeEntrySource: 'input', reportedTime: '30 minutes',
  })));
  expect(submitComponentProgress).toHaveBeenCalledTimes(1);
});

it('keeps manual time and keyboard focus when escaping the review and cancelling completion', async () => {
  await openReadingConfirmation();
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  const finishButton = screen.getByRole('button', { name: 'Finish' });
  finishButton.focus();
  fireEvent.click(finishButton);
  fireEvent.click(screen.getByRole('button', { name: /Input/ }));
  fireEvent.change(within(screen.getByRole('dialog')).getByLabelText('Minutes spent'), { target: { value: '1' } });
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
  const review = screen.getByRole('alertdialog');
  expect(review).toHaveTextContent('0 hours and 1 minute');
  const edit = within(review).getByRole('button', { name: 'Edit time' });
  const confirm = within(review).getByRole('button', { name: 'Confirm time' });
  fireEvent.keyDown(edit, { key: 'Tab', shiftKey: true });
  expect(confirm).toHaveFocus();
  fireEvent.keyDown(confirm, { key: 'Tab' });
  expect(edit).toHaveFocus();
  fireEvent.keyDown(edit, { key: 'Escape' });
  expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
  expect(within(screen.getByRole('dialog')).getByLabelText('Minutes spent')).toHaveValue('01');
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(finishButton).toHaveFocus();
  fireEvent.click(finishButton);
  expect(within(screen.getByRole('dialog')).getByLabelText('Minutes spent')).toHaveValue('01');
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it('saves explicitly confirmed hours once and disables review controls while saving', async () => {
  let resolveCompletion!: (response: ComponentProgressResponse) => void;
  vi.mocked(submitComponentProgress).mockImplementationOnce(() => new Promise(resolve => { resolveCompletion = resolve; }));
  await openReadingConfirmation();
  fireEvent.click(screen.getByRole('button', { name: /Input/ }));
  fireEvent.change(within(screen.getByRole('dialog')).getByLabelText('Hours spent'), { target: { value: '8' } });
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
  const confirm = screen.getByRole('button', { name: 'Confirm time' });
  expect(submitComponentProgress).not.toHaveBeenCalled();
  fireEvent.click(confirm);
  fireEvent.click(confirm);
  expect(confirm).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Edit time' })).toBeDisabled();
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', 'apprenticeship', '1', expect.objectContaining({
    timeTakenSeconds: 28800, timeEntrySource: 'input', reportedTime: '480 minutes',
  })));
  expect(submitComponentProgress).toHaveBeenCalledTimes(1);
  await act(async () => resolveCompletion({ record: progress } as unknown as ComponentProgressResponse));
});

it('accepts hours and minutes entered in the completion popup and submits manual time', async () => {
  await openReadingConfirmation();
  fireEvent.click(screen.getByRole('button', { name: /Input/ }));
  expect(screen.getByRole('button', { name: 'Confirm' })).toBeDisabled();
  const hours = screen.getAllByLabelText('Hours spent').at(-1)!;
  const minutes = screen.getAllByLabelText('Minutes spent').at(-1)!;
  fireEvent.change(hours, { target: { value: '1' } });
  fireEvent.change(minutes, { target: { value: '30' } });
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
  expect(submitComponentProgress).not.toHaveBeenCalled();
  expect(screen.getByRole('alertdialog')).toHaveTextContent('1 hour and 30 minutes');
  fireEvent.click(screen.getByRole('button', { name: 'Confirm time' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', 'apprenticeship', '1', expect.objectContaining({
    timeTakenSeconds: 5400, timeEntrySource: 'input',
  })));
});

it('rejects zero manual time and allows returning to the timer', async () => {
  await openReadingConfirmation();
  fireEvent.click(screen.getByRole('button', { name: /Input/ }));
  fireEvent.change(screen.getAllByLabelText('Hours spent').at(-1)!, { target: { value: '0' } });
  expect(screen.getByRole('button', { name: 'Confirm' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: /Timer/ }));
  expect(screen.getByRole('button', { name: 'Confirm' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', 'apprenticeship', '1', expect.objectContaining({ timeEntrySource: 'timer' })));
});

it('opens and completes the selected learner activity for an admin using the real permission hook', async () => {
  Object.assign(session.account, { role: 'admin', subjectType: 'staff', subjectId: 999 });
  mount();
  await finish();
  expect(await screen.findByRole('status')).toHaveTextContent('Completed');
  expect(screen.queryByText('You are viewing this learner read-only')).not.toBeInTheDocument();
  expect(submitComponentProgress).toHaveBeenCalledWith('C1', 'apprenticeship', '1', expect.objectContaining({ timeTakenSeconds: 1200 }));
  expect(session.account.role).toBe('admin');
  expect(session.account.subjectId).toBe(999);
});

it.each(['commercial', 'apprenticeship'])('lets staff complete their own linked %s activity with their staff identity', async kind => {
  Object.assign(session.account, { role: 'staff', subjectType: 'staff', subjectId: 999, learnerRecordId: 1 });
  mount('C1', kind);
  await finish();
  expect(await screen.findByRole('status')).toHaveTextContent('Completed');
  expect(screen.queryByText('You are viewing this learner read-only')).not.toBeInTheDocument();
  expect(submitComponentProgress).toHaveBeenCalledWith('C1', kind, '1', expect.objectContaining({ timeTakenSeconds: 1200 }));
  expect(session.account.role).toBe('staff');
  expect(session.account.subjectId).toBe(999);
});

it.each([null, 2])('keeps staff with linked learner %s read-only on somebody else’s activity', async learnerRecordId => {
  Object.assign(session.account, { role: 'staff', subjectType: 'staff', subjectId: 999, learnerRecordId });
  mount();
  expect(await screen.findByText('You are viewing this learner read-only')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Finish' })).not.toBeInTheDocument();
  expect(startTimeTracking).not.toHaveBeenCalled();
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it('keeps the saved completion visible and asks before moving to the next same-named activity', async () => {
  vi.mocked(fetchLearnerDetail).mockResolvedValueOnce(detail()).mockResolvedValue(detail(true));
  mount();
  await finish();

  expect(await screen.findByRole('status')).toHaveTextContent('Completed');
  expect(screen.getByRole('status')).toHaveTextContent('00:20');
  expect(screen.getByTestId('location')).toHaveTextContent('/C1');
  expect(screen.queryByRole('button', { name: 'Finish' })).not.toBeInTheDocument();
  expect(screen.getByText(/Locked activities have no learning content/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Recorded Session P1/ })).toBeDisabled();
  expect(submitComponentProgress).toHaveBeenCalledWith('C1', 'apprenticeship', '1', expect.objectContaining({ timeTakenSeconds: 1200 }));
  expect(startTimeTracking).toHaveBeenCalledTimes(1);

  fireEvent.click(screen.getByRole('button', { name: /Next activity:.*Week 2/ }));
  await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/C2'));
  // A fresh live session now opens the time prompt instead of locking Finish.
  expect(await screen.findByRole('button', { name: 'Finish' })).toBeEnabled();
  expect(screen.getByLabelText('Minutes spent')).toHaveValue('');
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(screen.queryByText(/1 done/)).not.toBeInTheDocument();
});

it('restores completion on reopening and expands only the selected repeated week', async () => {
  vi.mocked(fetchLearnerDetail).mockResolvedValue(detail(true));
  mount();
  expect(await screen.findByRole('status')).toHaveTextContent('Completed');
  expect(startTimeTracking).not.toHaveBeenCalled();
  const weekOne = screen.getByRole('button', { name: /^Week 1 · Marketing Week/ });
  const weekTwo = screen.getByRole('button', { name: /^Week 2 · Marketing Week/ });
  fireEvent.click(weekTwo);
  expect(weekTwo).toHaveAttribute('aria-expanded', 'true');
  expect(weekOne).toHaveAttribute('aria-expanded', 'false');
  expect(within(weekOne).getByText('Current')).toBeInTheDocument();
  expect(within(weekTwo).queryByText('Current')).not.toBeInTheDocument();
  fireEvent.click(weekOne);
  expect(weekOne).toHaveAttribute('aria-expanded', 'true');
  expect(weekTwo).toHaveAttribute('aria-expanded', 'false');
});

it('retains a successful save when reloading the activity list fails', async () => {
  vi.mocked(fetchLearnerDetail).mockResolvedValueOnce(detail()).mockRejectedValue(new Error('Network error'));
  mount();
  await finish();
  expect(await screen.findByRole('status')).toHaveTextContent('Completed');
  expect(await screen.findByRole('alert')).toHaveTextContent('Your completion was saved');
  expect(screen.queryByRole('button', { name: 'Confirm' })).not.toBeInTheDocument();
  expect(submitComponentProgress).toHaveBeenCalledTimes(1);
});

it('keeps a failed save open for retry without marking it complete', async () => {
  vi.mocked(submitComponentProgress).mockRejectedValue(new Error('Could not save progress'));
  mount();
  await finish();
  expect(await screen.findByText('Could not save progress')).toBeInTheDocument();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Confirm time' })).toBeEnabled();
  expect(screen.getByTestId('location')).toHaveTextContent('/C1');
});

it('offers both downloads when the original PDF is linked inside the reading', async () => {
  const reading = { ...first, type: 'reading', component: 'Reading',
    contentHtml: '<p>Source text</p><a href="/learner_api/materials/topic.pdf">Topic reading (PDF)</a>' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reading] } as unknown as LearnerDetail);
  mount();
  const original = await screen.findByRole('link', { name: 'Download original file' });
  expect(original).toHaveAttribute('href', '/learner_api/materials/topic.pdf');
  expect(original).toHaveAttribute('download', 'topic.pdf');
  expect(screen.getByRole('button', { name: 'Download highlighted reading' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Download reading as PDF' }));
  await waitFor(() => expect(downloadReadingPdf).toHaveBeenCalledWith('Reading', reading.contentHtml));
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it('shows a PDF error and allows retry without completing the activity', async () => {
  vi.mocked(downloadReadingPdf).mockRejectedValueOnce(new Error('Could not prepare PDF'));
  const reading = { ...first, type: 'reading', component: 'Reading', contentHtml: '<p>Source text</p>' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reading] } as unknown as LearnerDetail);
  mount();
  fireEvent.click(await screen.findByRole('button', { name: 'Download reading as PDF' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not prepare PDF');
  expect(screen.getByRole('button', { name: 'Download reading as PDF' })).toBeEnabled();
  expect(submitComponentProgress).not.toHaveBeenCalled();
});

it('prevents duplicate PDF requests while preparing the file', async () => {
  let resolvePdf: (() => void) | undefined;
  vi.mocked(downloadReadingPdf).mockImplementationOnce(() => new Promise<void>(resolve => { resolvePdf = resolve; }));
  const reading = { ...first, type: 'reading', component: 'Reading', contentHtml: '<p>Source text</p>' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reading] } as unknown as LearnerDetail);
  mount();
  fireEvent.click(await screen.findByRole('button', { name: 'Download reading as PDF' }));
  const pending = screen.getByRole('button', { name: 'Preparing PDF…' });
  expect(pending).toBeDisabled();
  fireEvent.click(pending);
  expect(downloadReadingPdf).toHaveBeenCalledTimes(1);
  resolvePdf?.();
  await screen.findByRole('button', { name: 'Download reading as PDF' });
});


it.each(['podcast', 'audio'])('saves five minutes of muted background %s, excluding loading and buffering', async (type) => {
  const audioComponent = { ...first, type, component: 'Podcast', audioUrl: 'https://example.test/lesson.mp3' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [audioComponent] } as unknown as LearnerDetail);
  vi.mocked(startTimeTracking).mockResolvedValue({
    sessionId: 'S1', trackingToken: 'token', startedAt: new Date().toISOString(), countingMode: 'active_playback',
  });
  let now = 0;
  vi.spyOn(performance, 'now').mockImplementation(() => now);
  let visibility: 'visible' | 'hidden' = 'visible';
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
  const { container } = mount();
  await screen.findByText('Listen, then finish and reflect below.');
  const audio = container.querySelector('audio')!;
  audio.muted = true;
  fireEvent.play(audio);
  now += 60000; // Waiting for the first playable media frame is not study time.
  fireEvent.playing(audio);
  act(() => { visibility = 'hidden'; document.dispatchEvent(new Event('visibilitychange')); });
  now += 120000; // No interval callback: simulate the browser throttling this tab.
  fireEvent.waiting(audio);
  now += 120000;
  fireEvent.playing(audio);
  now += 180000;
  fireEvent.pause(audio);
  act(() => { visibility = 'visible'; document.dispatchEvent(new Event('visibilitychange')); });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  const confirm = await screen.findByRole('button', { name: 'Confirm' });
  expect(screen.getAllByText('00:05:00').length).toBeGreaterThan(0);
  fireEvent.click(confirm);
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', 'apprenticeship', '1', expect.objectContaining({
    timeTakenSeconds: 300, timeEntrySource: 'timer', trackingToken: 'token',
  })));
  expect(startTimeTracking).toHaveBeenCalledWith('component', 'C1', 'apprenticeship', '1', 'active_playback');
});


it('retains scalar-only legacy drafts and starts a separate current-client session', async () => {
  const key = 'learner_activity_timer:v1:apprenticeship:1:C1';
  const saved = JSON.stringify({ elapsedSeconds: 300, session: { sessionId: 'LEGACY', trackingToken: 'legacy-token',
    startedAt: new Date().toISOString(), countingMode: 'visible_page' } });
  localStorage.setItem(key, saved);
  const audio = { ...first, type: 'podcast', component: 'Podcast', audioUrl: 'https://example.test/lesson.mp3' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [audio] } as unknown as LearnerDetail);
  mount();
  await screen.findByText(/earlier timing draft is retained for separate review/i);
  await waitFor(() => expect(startTimeTracking).toHaveBeenCalledTimes(1));
  expect(localStorage.getItem(key)).toBe(saved);
  expect(JSON.parse(localStorage.getItem(key.replace(':v1:', ':v2:'))!).elapsedSeconds).toBe(0);
  expect(checkpointTimeTracking).not.toHaveBeenCalled();
});

it('preserves a saved audio session and flushes the last seconds when leaving the page', async () => {
  const key = 'learner_activity_timer:v2:apprenticeship:1:C1';
  const savedSession = { sessionId: 'OLD', trackingToken: 'old-token', startedAt: new Date(Date.now() - 600000).toISOString(), countingMode: 'visible_page' };
  localStorage.setItem(key, JSON.stringify({ elapsedSeconds: 300, session: savedSession }));
  const audioComponent = { ...first, type: 'podcast', component: 'Podcast', audioUrl: 'https://example.test/lesson.mp3' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [audioComponent] } as unknown as LearnerDetail);
  let now = 0;
  vi.spyOn(performance, 'now').mockImplementation(() => now);
  const { container, unmount } = mount();
  await screen.findByRole('timer', { name: 'Time on this activity: 00 hours, 05 minutes, 00 seconds' });
  expect(startTimeTracking).not.toHaveBeenCalled();
  now = 60000;
  fireEvent.playing(container.querySelector('audio')!);
  now += 12000;
  unmount();
  expect(JSON.parse(localStorage.getItem(key)!)).toEqual({ elapsedSeconds: 312, session: savedSession });
});

it('revalidates a reward draft with the server instead of discarding it for device clock skew', async () => {
  const key = 'learner_activity_timer:v2:apprenticeship:1:C1';
  const savedSession = { sessionId: 'REWARD', trackingToken: 'saved-token', startedAt: '2099-01-01T00:00:00Z', countingMode: 'visible_page' as const, rewardTracking: true };
  localStorage.setItem(key, JSON.stringify({ elapsedSeconds: 300, session: savedSession }));
  vi.mocked(resumeTimeTracking).mockResolvedValue(savedSession);
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [{ ...first, type: 'podcast', component: 'Podcast', audioUrl: 'https://example.test/lesson.mp3' }] } as unknown as LearnerDetail);
  vi.spyOn(performance, 'now').mockReturnValue(0);
  mount();
  await screen.findByRole('timer', { name: 'Time on this activity: 00 hours, 05 minutes, 00 seconds' });
  await waitFor(() => expect(resumeTimeTracking).toHaveBeenCalledWith(savedSession, 'component', 'C1'));
  expect(startTimeTracking).not.toHaveBeenCalled();
  expect(JSON.parse(localStorage.getItem(key)!)).toEqual({ elapsedSeconds: 300, session: savedSession });
});

it('keeps an expired reward draft after a failed recovery and restores its original time on retry', async () => {
  const key = 'learner_activity_timer:v2:apprenticeship:1:C1';
  const old = { sessionId: 'EXPIRED', trackingToken: 'old-token', startedAt: '2026-01-01T00:00:00Z', countingMode: 'visible_page' as const, rewardTracking: true };
  localStorage.setItem(key, JSON.stringify({ elapsedSeconds: 300, session: old }));
  vi.mocked(resumeTimeTracking).mockRejectedValue(Object.assign(new Error('The activity timing session has expired.'), { code: 'expired_tracking_session' }));
  vi.mocked(checkpointTimeTracking).mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ ...old, persistent: true, savedSeconds: 300 });
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [{ ...first, type: 'podcast', component: 'Podcast', audioUrl: 'https://example.test/lesson.mp3' }] } as unknown as LearnerDetail);
  mount();
  const restart = await screen.findByRole('button', { name: 'Restore saved time' });
  expect(startTimeTracking).not.toHaveBeenCalled();
  fireEvent.click(restart);
  await waitFor(() => expect(JSON.parse(localStorage.getItem(key)!).session.persistent).toBe(true));
  expect(JSON.parse(localStorage.getItem(`${key}:expired:EXPIRED`)!)).toMatchObject({ session: old, elapsedSeconds: 300 });
  expect(JSON.parse(localStorage.getItem(key)!).elapsedSeconds).toBe(300);
  expect(JSON.parse(localStorage.getItem(key)!).session.sessionId).toBe('EXPIRED');
  expect(startTimeTracking).not.toHaveBeenCalled();
});

it.each(['commercial', 'apprenticeship'])('restores a multi-day %s reading draft and confirms the same accumulated time', async kind => {
  const key = `learner_activity_timer:v2:${kind}:1:C1`;
  const old = { sessionId: 'DURABLE', trackingToken: 'same-signed-token', startedAt: '2026-01-01T00:00:00Z',
    countingMode: 'visible_page' as const, persistent: true };
  localStorage.setItem(key, JSON.stringify({ elapsedSeconds: 300, session: old }));
  vi.mocked(checkpointTimeTracking).mockResolvedValue({ ...old, savedSeconds: 360 });
  vi.spyOn(performance, 'now').mockReturnValue(0);
  const reading = { ...first, type: 'reading', component: 'Reading', contentHtml: '<p>Synthetic reading</p>' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reading] } as unknown as LearnerDetail);
  mount('C1', kind);
  await screen.findByRole('timer', { name: 'Time on this activity: 00 hours, 06 minutes, 00 seconds' });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', kind, '1', expect.objectContaining({
    trackingToken: old.trackingToken, timeTakenSeconds: 360,
  })));
  expect(startTimeTracking).not.toHaveBeenCalled();
});

it.each(['commercial', 'apprenticeship'].flatMap(kind =>
  [false, true].map(pendingStart => ({ kind, pendingStart })),
))('offers recovery inside the reflection popup and preserves the entered duration after an offline save ($kind, pending start: $pendingStart)', async ({ kind, pendingStart }) => {
  session.outsideWorkingHours = false;
  const persistent = { sessionId: 'OFFLINE', trackingToken: 'original-token', startedAt: new Date().toISOString(),
    countingMode: 'visible_page' as const, persistent: true };
  let finishStart!: (value: typeof persistent) => void;
  vi.mocked(startTimeTracking).mockReturnValue(pendingStart
    ? new Promise(resolve => { finishStart = resolve; })
    : Promise.resolve(persistent));
  vi.mocked(checkpointTimeTracking).mockRejectedValueOnce(new Error('Connection lost. Your draft is kept.'))
    .mockImplementation(async value => ({ ...value, persistent: true, savedSeconds: 300 }));
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [{ ...first, reflectionRequired: true }] } as unknown as LearnerDetail);
  mount('C1', kind);
  fireEvent.change(await screen.findByLabelText('Minutes spent'), { target: { value: '20' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  const dialog = await screen.findByRole('dialog', { name: 'Do you want to complete a reflection?' });
  fireEvent.click(within(dialog).getByRole('button', { name: 'No, finish without reflection' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm time' }));
  if (pendingStart) await act(async () => { finishStart(persistent); });
  const restore = await within(dialog).findByRole('button', { name: 'Restore saved time' });
  await waitFor(() => expect(restore).toBeEnabled());
  expect(JSON.parse(localStorage.getItem(`learner_activity_timer:v2:${kind}:1:C1`)!)).toMatchObject({
    session: { sessionId: 'OFFLINE', trackingToken: 'original-token' },
  });
  fireEvent.click(restore);
  await screen.findByText(/Your time has been restored/);
  fireEvent.click(within(dialog).getByRole('button', { name: 'No, finish without reflection' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', kind, '1', expect.objectContaining({
    trackingToken: 'original-token', timeTakenSeconds: 1200, timeEntrySource: 'input', skipReflection: true,
  })));
  expect(startTimeTracking).toHaveBeenCalledTimes(1);
});

it('keeps a review-required timing error visible without offering a misleading restore', async () => {
  const message = 'Some time needs review. Your draft is kept. Please contact support before finishing.';
  vi.mocked(submitComponentProgress).mockRejectedValueOnce(Object.assign(new Error(message), { code: 'observation_outside_timing_lease' }));
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [
    { ...first, type: 'reading', reflectionRequired: true, contentHtml: '<p>Synthetic reading</p>' },
  ] } as unknown as LearnerDetail);
  mount();
  fireEvent.click(await screen.findByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: 'No, finish without reflection' }));
  expect(await screen.findByText(message)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Restore saved time' })).not.toBeInTheDocument();
  expect(localStorage.getItem('learner_activity_timer:v2:apprenticeship:1:C1')).not.toBeNull();
});

it('retries a persistent reading checkpoint on reconnect without erasing the draft', async () => {
  const persistent = { sessionId: 'PERIODIC', trackingToken: 'signed', startedAt: new Date().toISOString(),
    countingMode: 'visible_page' as const, persistent: true };
  vi.mocked(startTimeTracking).mockResolvedValue(persistent);
  vi.mocked(checkpointTimeTracking).mockRejectedValueOnce(new Error('offline'))
    .mockImplementation(async (value, _activity, _id, _kind, _learner, seconds) => ({ ...value, savedSeconds: seconds }));
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [
    { ...first, type: 'reading', contentHtml: '<p>Synthetic reading</p>' },
  ] } as unknown as LearnerDetail);
  mount();
  await screen.findByText('Synthetic reading');
  // Trigger the same sync path as the interval without changing the activity clock.
  act(() => window.dispatchEvent(new Event('online')));
  await screen.findByText(/Your draft is kept on this device.*offline/);
  expect(JSON.parse(localStorage.getItem('learner_activity_timer:v2:apprenticeship:1:C1')!).session.sessionId).toBe('PERIODIC');
  act(() => window.dispatchEvent(new Event('online')));
  await waitFor(() => expect(screen.queryByText(/Your draft is kept on this device.*offline/)).not.toBeInTheDocument());
  expect(checkpointTimeTracking).toHaveBeenCalledTimes(2);
});


it.each([
  { source: 'timer', seconds: 300, clock: '00:05:00', savedClock: '05:00' },
  { source: 'input', seconds: 2400, clock: '00:40:00', savedClock: '40:00' },
])('shows the chosen $source duration in confirmation, saved completion and after reopening', async ({ source, seconds, clock, savedClock }) => {
  vi.spyOn(performance, 'now').mockReturnValue(0);
  const reading = { ...first, type: 'reading', component: 'Reading', expectedOtjh: 14, contentHtml: '<p>Learning material</p>' };
  const pending = { ...detail(), components: [reading] } as LearnerDetail;
  const savedRecord = { ...progress, timeTaken: savedClock, reportedTime: `${seconds / 60} minutes` };
  const saved = { ...pending, componentProgress: [savedRecord] } as unknown as LearnerDetail;
  vi.mocked(fetchLearnerDetail).mockResolvedValueOnce(pending).mockResolvedValue(saved);
  vi.mocked(submitComponentProgress).mockResolvedValue({ record: savedRecord } as unknown as ComponentProgressResponse);
  localStorage.setItem('learner_activity_timer:v2:apprenticeship:1:C1', JSON.stringify({
    elapsedSeconds: 300,
    session: { sessionId: 'S1', trackingToken: 'token', startedAt: new Date().toISOString(), countingMode: 'visible_page' },
  }));
  const { unmount } = mount();
  fireEvent.change(await screen.findByLabelText('Minutes spent'), { target: { value: '40' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  await screen.findByRole('button', { name: 'Confirm' });
  fireEvent.click(screen.getByRole('button', { name: source === 'timer' ? /Timer/ : /Input/ }));
  expect(screen.getByText('Save time').parentElement).toHaveTextContent(clock);
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
  if (source === 'input') fireEvent.click(await screen.findByRole('button', { name: 'Confirm time' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', 'apprenticeship', '1', expect.objectContaining({
    timeTakenSeconds: seconds, timeEntrySource: source, reportedTime: `${seconds / 60} minutes`, plannedOtjh: '14h',
  })));
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(clock));
  unmount();
  mount();
  expect(await screen.findByRole('status')).toHaveTextContent(clock);
  expect(submitComponentProgress).toHaveBeenCalledTimes(1);
});

it('carries selected input time into the reflection instead of its fourteen planned hours', async () => {
  const reading = { ...first, type: 'reading', component: 'Reading', expectedOtjh: 14, reflectionRequired: true, contentHtml: '<p>Learning material</p>' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reading] } as unknown as LearnerDetail);
  mount();
  fireEvent.change(await screen.findByLabelText('Minutes spent'), { target: { value: '40' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Yes, add reflection' }));
  fireEvent.click(await screen.findByRole('button', { name: 'OTJH' }));
  expect(screen.getByLabelText('Selected activity time')).toHaveValue('00:40:00');
  expect(screen.queryByLabelText('Actual time spent (hours)')).not.toBeInTheDocument();
});

it.each(['commercial', 'apprenticeship'])('uses the final lower reflection time when completing reading for %s', async kind => {
  const reading = { ...first, type: 'reading', component: 'Reading', reflectionRequired: true, contentHtml: '<p>Synthetic reading</p>' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [reading] } as unknown as LearnerDetail);
  vi.mocked(loadLearningReflectionSubmission).mockResolvedValue({ status: 'draft', learningReflection: 'Learning '.repeat(100),
    applicationType: 'apply_now', applicationText: 'Apply at work', selectedBenefits: ['Improved productivity'],
    benefitExplanation: 'Help the team', dateCompleted: '2026-10-01', completedDuringPaidHours: 'yes',
    otjhConfirmed: true, signedDeclaration: true } as StoredLearningReflectionSubmission);
  vi.mocked(saveLearningReflectionSubmission).mockResolvedValue({ id: 'synthetic-draft', status: 'submitted_for_tutor_review' });
  mount('C1', kind);
  fireEvent.change(await screen.findByLabelText('Minutes spent'), { target: { value: '90' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Yes, add reflection' }));
  await waitFor(() => expect(screen.getByLabelText('Selected activity time')).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Review' }));
  fireEvent.change(screen.getByLabelText('Selected activity time'), { target: { value: '00:15:00' } });
  fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
  expect(submitComponentProgress).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm time' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', kind, '1', expect.objectContaining({
    timeTakenSeconds: 900, reportedTime: '15 minutes', timeEntrySource: 'input',
  })));
  expect(saveLearningReflectionSubmission).toHaveBeenCalledWith(expect.objectContaining({ actualTimeHours: '0.25' }));
});


it('freezes reading on refresh and resumes the saved seconds only after the reading loads again', async () => {
  const events = vi.spyOn(window, 'addEventListener');
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
  const key = 'learner_activity_timer:v2:apprenticeship:1:C1';
  const savedSession = { sessionId: 'READING', trackingToken: 'reading-token', startedAt: new Date().toISOString(), countingMode: 'visible_page' };
  localStorage.setItem(key, JSON.stringify({ elapsedSeconds: 31, session: savedSession }));
  const reading = { ...first, type: 'reading', component: 'Reading', contentHtml: '<p>Synthetic reading content</p>' };
  const readingDetail = { ...detail(), components: [reading] } as unknown as LearnerDetail;
  vi.mocked(fetchLearnerDetail).mockResolvedValue(readingDetail);
  let now = 0;
  vi.spyOn(performance, 'now').mockImplementation(() => now);
  const { unmount } = mount();
  await screen.findByRole('timer', { name: 'Time on this activity: 00 hours, 00 minutes, 31 seconds' });
  await waitFor(() => expect(events).toHaveBeenCalledWith('beforeunload', expect.any(Function)));
  now = 2000;
  act(() => window.dispatchEvent(new Event('beforeunload')));
  expect(JSON.parse(localStorage.getItem(key)!).elapsedSeconds).toBe(33);
  now = 32000;
  act(() => window.dispatchEvent(new Event('pagehide')));
  unmount();
  expect(JSON.parse(localStorage.getItem(key)!).elapsedSeconds).toBe(33);

  let resolveReading!: (value: LearnerDetail) => void;
  vi.mocked(fetchLearnerDetail).mockImplementationOnce(() => new Promise(resolve => { resolveReading = resolve; }));
  mount();
  expect(screen.queryByRole('timer')).not.toBeInTheDocument();
  now = 62000;
  expect(JSON.parse(localStorage.getItem(key)!).elapsedSeconds).toBe(33);
  await act(async () => resolveReading(readingDetail));
  await screen.findByRole('timer', { name: 'Time on this activity: 00 hours, 00 minutes, 33 seconds' });
  now = 64000;
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', 'apprenticeship', '1', expect.objectContaining({
    timeTakenSeconds: 35, timeEntrySource: 'timer', trackingToken: 'reading-token',
  })));
});


it.each(['timer', 'input'])('excludes muted video time while preserving the selected %s duration on save', async (source) => {
  const videoComponent = { ...first, type: 'video', component: 'Video lesson', videoUrl: 'https://example.test/lesson.mp4' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(), components: [videoComponent] } as unknown as LearnerDetail);
  vi.mocked(startTimeTracking).mockResolvedValue({
    sessionId: 'S1', trackingToken: 'token', startedAt: new Date().toISOString(), countingMode: 'active_playback',
  });
  const seconds = source === 'timer' ? 5 : 2400;
  const savedClock = source === 'timer' ? '00:05' : '40:00';
  vi.mocked(submitVideoProgress).mockResolvedValue({
    record: { ...progress, kind: 'video', timeTaken: savedClock, claimedSeconds: seconds },
  } as unknown as VideoProgressResponse);
  let now = 0;
  vi.spyOn(performance, 'now').mockImplementation(() => now);
  let visibility: 'visible' | 'hidden' = 'visible';
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visibility);
  const { container } = mount();
  await screen.findByRole('button', { name: 'Finish' });
  const video = container.querySelector('video')!;
  video.muted = true;
  fireEvent.playing(video);
  now += 60000;
  act(() => { visibility = 'hidden'; document.dispatchEvent(new Event('visibilitychange')); });
  video.muted = false;
  fireEvent.volumeChange(video);
  now += 2000;
  video.muted = true;
  fireEvent.volumeChange(video);
  expect(screen.getByRole('timer')).toHaveAccessibleName('Time on this activity: 00 hours, 00 minutes, 02 seconds');
  now += 120000;
  video.volume = 0;
  video.muted = false;
  fireEvent.volumeChange(video);
  now += 60000;
  video.volume = 0.5;
  fireEvent.volumeChange(video);
  now += 3000;
  fireEvent.pause(video);
  expect(screen.getByRole('timer')).toHaveAccessibleName('Time on this activity: 00 hours, 00 minutes, 05 seconds');
  expect(JSON.parse(localStorage.getItem('learner_activity_timer:v2:apprenticeship:1:C1')!).elapsedSeconds).toBe(5);
  act(() => { visibility = 'visible'; document.dispatchEvent(new Event('visibilitychange')); });
  if (source === 'input') fireEvent.change(screen.getByLabelText('Minutes spent'), { target: { value: '40' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  const confirm = await screen.findByRole('button', { name: 'Confirm' });
  expect(screen.getByText('Save time').parentElement).toHaveTextContent(source === 'timer' ? '00:00:05' : '00:40:00');
  fireEvent.click(confirm);
  if (source === 'input') fireEvent.click(await screen.findByRole('button', { name: 'Confirm time' }));
  await waitFor(() => expect(submitVideoProgress).toHaveBeenCalledWith('C1', 'apprenticeship', '1', expect.objectContaining({
    timeTakenSeconds: seconds, timeEntrySource: source, trackingToken: 'token', reportedTime: `${seconds / 60} minutes`,
  })));
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(source === 'timer' ? '00:00:05' : '00:40:00'));
});


it.each([
  { choice: 'correct', label: 'Correct recorded time', total: 1200 },
  { choice: 'add', label: 'Add more learning time', total: 4800 },
  { choice: 'retry', label: 'Record another attempt', total: 3600 },
] as const)('applies $choice without losing the previous attempt or timer evidence', async ({ choice, label, total }) => {
  const reading = { ...first, type: 'reading', component: 'Reading', contentHtml: '<p>Learning material</p>' };
  const original = { ...progress, claimedSeconds: 3600, timeTrackingSource: 'signed:input', timeTaken: '60:00' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(true), components: [reading], componentProgress: [original] } as unknown as LearnerDetail);
  vi.mocked(submitComponentProgress).mockResolvedValue({ record: { ...original, countedSeconds: total } } as unknown as ComponentProgressResponse);
  mount();
  fireEvent.click(await screen.findByRole('button', { name: 'Record another attempt' }));
  fireEvent.click(screen.getByRole('radio', { name: new RegExp('^' + label) }));
  if (choice === 'correct') fireEvent.change(screen.getByRole('textbox', { name: 'Reason for time correction' }), { target: { value: 'I recorded the wrong duration.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  fireEvent.change(await screen.findByLabelText('Hours spent'), { target: { value: '0' } });
  fireEvent.change(screen.getByLabelText('Minutes spent'), { target: { value: '20' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  await screen.findByRole('dialog', { name: 'Confirm reading completion?' });
  expect(screen.getByText('Save time').parentElement).toHaveTextContent(choice === 'correct' ? '00:20:00' : choice === 'add' ? '01:20:00' : '01:00:00');
  fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm time' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledWith('C1', 'apprenticeship', '1', expect.objectContaining({
    timeTakenSeconds: 1200, timeEntrySource: 'input', retakeTimeChoice: choice, retakePreviousSeconds: 3600,
  })));
  expect(original.claimedSeconds).toBe(3600);
});

it('guides a learner back to edit an addition above eight hours, then saves exactly eight once', async () => {
  const reading = { ...first, type: 'reading', component: 'Reading', contentHtml: '<p>Learning material</p>' };
  vi.mocked(fetchLearnerDetail).mockResolvedValue({ ...detail(true), components: [reading], componentProgress: [{ ...progress, timeTaken: '360:00' }] } as unknown as LearnerDetail);
  mount();
  fireEvent.click(await screen.findByRole('button', { name: 'Record another attempt' }));
  fireEvent.click(screen.getByRole('radio', { name: /^Add more learning time/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
  fireEvent.change(await screen.findByLabelText('Hours spent'), { target: { value: '3' } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  const dialog = await screen.findByRole('dialog', { name: 'Confirm reading completion?' });
  expect(within(dialog).getByRole('alert')).toHaveTextContent('make 9 hours');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }));
  expect(submitComponentProgress).not.toHaveBeenCalled();
  expect(within(dialog).getByLabelText('Hours spent')).toHaveValue('03');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Edit entered time' }));
  await waitFor(() => expect(within(dialog).getByLabelText('Hours spent')).toHaveFocus());
  fireEvent.change(within(dialog).getByLabelText('Hours spent'), { target: { value: '2' } });
  expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument();
  expect(within(dialog).getByText('Save time').parentElement).toHaveTextContent('08:00:00');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm time' }));
  await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledExactlyOnceWith('C1', 'apprenticeship', '1', expect.objectContaining({
    timeTakenSeconds: 7200, retakeTimeChoice: 'add', retakePreviousSeconds: 21600,
  })));
});
