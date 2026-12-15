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
(globalThis as Record<string, unknown>).AppIcon = ({ className }: {
    className?: string;
}) => <i className={className}/>;
const session = vi.hoisted(() => ({
    account: { role: 'learner' as 'learner' | 'admin' | 'staff', subjectType: 'learner', subjectId: 1, learnerRecordId: null as number | null },
    isInitialized: true,
    accessOpen: true,
    outsideWorkingHours: true,
    holidayCalendarReady: true,
    holidays: [] as {
        start: string;
        end: string;
        label?: string;
    }[],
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
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children, pageSubtitle }: {
        children: ReactNode;
        pageSubtitle: string;
    }) => <main><p>{pageSubtitle}</p>{children}</main> }));
vi.mock('./AssignmentSubmissionWizard', () => ({ AssignmentSubmissionWizard: ({ questionFiles, onSubmitProgress }: {
        questionFiles?: {
            url: string;
            fileName: string;
        }[];
        onSubmitProgress: (answers: {
            assignmentAnswer: string;
            whatYouLearned: string;
            businessImpact: string;
            timeTakenSeconds: number;
            timeEntrySource: 'input';
        }) => Promise<void>;
    }) => <div>{questionFiles?.map(file => <span key={file.url} data-testid="assignment-instruction" data-url={file.url}>{file.fileName}</span>)}
  <button onClick={() => void onSubmitProgress({ assignmentAnswer: 'Work', whatYouLearned: 'Learning', businessImpact: 'Impact', timeTakenSeconds: 3600, timeEntrySource: 'input' })}>Submit synthetic assignment</button>
    </div> }));
vi.mock('@/components/feature/SessionResults', () => ({
    SessionResults: ({ onRecordingWatchTimeChange, recordingDate, recordingsOnly }: {
        onRecordingWatchTimeChange?: (seconds: number) => void;
        recordingDate?: string;
        recordingsOnly?: boolean;
    }) => (<button type="button" data-recording-date={recordingDate} data-recordings-only={recordingsOnly} onClick={() => onRecordingWatchTimeChange?.(37)}>Simulate recording watch</button>),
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
function mount(id = 'C1', kind = 'apprenticeship', studio = false) {
    return render(<MemoryRouter initialEntries={[`/learner/component/${kind}/1/${id}${studio ? '?studio=1' : ''}`]}>
    <Location /><Routes><Route path="/learner/component/:kind/:id/:componentId" element={<LearnerProgrammeGate><ComponentViewPage /></LearnerProgrammeGate>}/></Routes>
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
it.each(['commercial', 'apprenticeship'])('keeps the %s native weeks, timer and entered duration through reading-view switching, then saves once', async (kind) => {
    mount('C1', kind, true);
    fireEvent.change(await screen.findByLabelText('Minutes spent'), { target: { value: '17' } });
    await waitFor(() => expect(startTimeTracking).toHaveBeenCalledTimes(1));
    expect(screen.getByLabelText('Activity recorded time')).toHaveTextContent('Expected time');
    expect(screen.getByRole('complementary', { name: 'Module activities' })).toBeVisible();
    expect(screen.queryByRole('navigation', { name: 'Studio week activities' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Standard view' }));
    expect(screen.getByLabelText('Minutes spent')).toHaveValue('17');
    fireEvent.click(screen.getByRole('button', { name: 'Comfortable reading' }));
    expect(screen.getByLabelText('Minutes spent')).toHaveValue('17');
    expect(startTimeTracking).toHaveBeenCalledTimes(1);
    expect(submitComponentProgress).not.toHaveBeenCalled();
    await finish();
    await waitFor(() => expect(submitComponentProgress).toHaveBeenCalledExactlyOnceWith('C1', kind, '1', expect.objectContaining({ timeTakenSeconds: 1200, timeEntrySource: 'input' })));
});
