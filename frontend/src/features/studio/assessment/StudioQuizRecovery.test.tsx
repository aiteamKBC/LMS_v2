import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import QuizTakePage from '@/pages/learner/quiz-take/page';
import { CompletionValidationError } from '@/lib/completionValidation';
import { ActivityTimeConflictError } from '@/lib/activityTimeConflict';
import { ActivityDialogPresentation } from '@/components/feature/ActivityDialogPresentation';
import { ExplicitDialogDismissal } from '@/components/feature/DialogDismissalPolicy';
import { StudioDialog } from '../lovable/StudioDialog';
import { StudioQuizRoom } from './StudioQuizRoom';
import type { ReactNode } from 'react';

const mocks = vi.hoisted(() => ({ detail: vi.fn(), quiz: vi.fn(), start: vi.fn(), submit: vi.fn(), checkpoint: vi.fn() }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { id: 7, role: 'learner', subjectType: 'learner', subjectId: 42 } }, isInitialized: true }) }));
vi.mock('@/hooks/useLearnerWorkspaceAccess', () => ({ useLearnerWorkspaceAccess: () => ({ canProgress: true }) }));
vi.mock('@/hooks/useComponentAccessWindow', () => ({ useComponentAccessWindow: () => ({ open: true, holidays: [{ start: '2026-04-06', end: '2026-04-06', label: 'Easter Monday' }] }) }));
vi.mock('@/hooks/useMyLearner', () => ({ rememberLearner: vi.fn() }));
vi.mock('@/api/learnerDetail', () => ({ fetchLearnerDetail: mocks.detail }));
vi.mock('./studioQuizRequirements', () => ({ fetchStudioQuizRequirements: mocks.detail }));
vi.mock('@/api/quizzes', () => ({ fetchQuiz: mocks.quiz, submitQuizAttempt: mocks.submit,
  generateQuizReading: vi.fn(async () => ({ completed: true, material: { title: 'Saved reading', sections: [], keyTakeaways: [] } })), completeQuizReading: vi.fn() }));
vi.mock('@/api/timeTracking', () => ({ startTimeTracking: mocks.start, checkpointTimeTracking: mocks.checkpoint }));
vi.mock('@/api/reflectionSubmission', () => ({ loadLearningReflectionSubmission: vi.fn(async () => null) }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: ReactNode }) => <>{children}</> }));

const detail = { modules: [], week: [], ksbs: [], quizAttempts: [], components: [
  { componentId: 'QUIZ', component: 'Canonical quiz', quizMeta: { quizId: 17 }, reflectionRequired: false },
] };
const quiz = { id: 17, title: 'Canonical quiz', duration: null, questions: [{ id: 1, text: 'Choose a channel', type: 'single_choice', points: 1, answers: [{ id: 10, text: 'Organic' }, { id: 11, text: 'Paid' }] }] };
const result = { attempt: { quizId: 17, attempt: 1, grade: 1, passed: true, achievedScore: 1, totalScore: 1, timeTaken: '10:00', verifiedSeconds: 600 }, grade: 1, passed: true, achievedScore: 1, totalScore: 1, earned: 1, possible: 1, breakdown: [], timeTaken: '10:00' };
const correctionName = 'Please review your completion date and time';

beforeEach(() => {
  vi.resetAllMocks(); localStorage.clear();
  mocks.detail.mockResolvedValue(detail); mocks.quiz.mockResolvedValue(quiz);
  mocks.start.mockResolvedValue({ trackingToken: 'canonical-token', sessionId: 'canonical-session', startedAt: '2026-01-15T10:00:00Z' });
  mocks.submit.mockResolvedValue(result);
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('Unexpected network request'))));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe.each(['Tab', 'Studio'] as const)('%s quiz completion parity', view => {
  async function start(kind: 'commercial' | 'apprenticeship' = 'commercial') {
    render(<MemoryRouter initialEntries={[`/learner/quiz/${kind}/42/17`]}>
      {view === 'Studio' ? <ActivityDialogPresentation.Provider value="studio"><ExplicitDialogDismissal.Provider value={true}>
        <StudioDialog title="Studio quiz" onClose={() => {}}><StudioQuizRoom kind={kind} learnerId="42" componentId="QUIZ" quizId={17} title="Canonical quiz" presentation="reference"
          navigation={{ weekHref: '/week', pointHref: '/point', pointLabel: 'Point', eyebrow: 'Quiz', completionHref: null }} /></StudioDialog>
      </ExplicitDialogDismissal.Provider></ActivityDialogPresentation.Provider>
        : <Routes><Route path="/learner/quiz/:kind/:id/:quizId" element={<QuizTakePage />} /></Routes>}
    </MemoryRouter>);
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    fireEvent.click(screen.getByRole('button', { name: /Organic/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
  }
  const correct = (date = '2026-01-15') => {
    fireEvent.change(screen.getByLabelText('Completion date'), { target: { value: date } });
    fireEvent.change(screen.getByLabelText('Completion time'), { target: { value: '14' } });
    fireEvent.change(screen.getByLabelText('Completion minutes'), { target: { value: '30' } });
  };
  const finalSubmit = () => fireEvent.click(screen.getByRole('button', { name: 'Final Submit' }));

  it.each([
    ['weekend', 'Saturday is not a working day.', ''],
    ['holiday', 'Bank holiday: Easter Monday.', 'Easter Monday'],
    ['outside_working_hours', 'Outside official working hours.', ''],
  ] as const)('recovers %s with the same answers, timing identity and a single successful result', async (reason, message, holiday) => {
    mocks.submit.mockRejectedValueOnce(new CompletionValidationError(message, reason, holiday));
    await start();
    const dialog = await screen.findByRole('dialog', { name: correctionName });
    expect(dialog).toBeVisible();
    if (view === 'Studio') expect(dialog.parentElement).toHaveStyle({ zIndex: 140 });
    else expect(dialog.parentElement).not.toHaveAttribute('data-studio-completion-recovery');
    await waitFor(() => expect(document.activeElement).toBe(dialog));
    expect(mocks.submit).toHaveBeenCalledOnce();
    expect(screen.queryByText('Quiz Passed!')).toBeNull();
    if (holiday) expect(within(dialog).getByText(/Reason:/)).toHaveTextContent(holiday);
    correct(); finalSubmit();
    await waitFor(() => expect(screen.queryByRole('dialog', { name: correctionName })).toBeNull());
    expect(mocks.submit).toHaveBeenCalledTimes(2);
    const [original, corrected] = mocks.submit.mock.calls.map(call => call[3]);
    expect(corrected).toEqual({ ...original, declaredCompletedAt: '2026-01-15T14:30:00' });
    expect(corrected.answers).toEqual({ '1': 10 });
    expect(corrected.componentId).toBe('QUIZ'); expect(corrected.trackingToken).toBe('canonical-token');
    expect(mocks.start).toHaveBeenCalledOnce();
    expect(screen.getAllByText(/10:00/).length).toBeGreaterThan(0);
    expect(view === 'Studio' ? screen.getByText('Passed', { exact: true }) : screen.getByText('Quiz Passed!')).toBeVisible();
  });

  it.each(['commercial', 'apprenticeship'] as const)('submits a valid %s attempt once without correction', async kind => {
    await start(kind); await waitFor(() => expect(mocks.submit).toHaveBeenCalledOnce());
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Finish Quiz' })).toBeNull());
    expect(screen.queryByRole('dialog', { name: correctionName })).toBeNull();
    expect(mocks.submit).toHaveBeenCalledWith(17, kind, '42', expect.objectContaining({ answers: { '1': 10 }, declaredCompletedAt: undefined }));
  });

  it('keeps invalid corrected dates and server failures editable without losing the submission', async () => {
    mocks.submit.mockRejectedValueOnce(new CompletionValidationError('Weekend', 'weekend'))
      .mockRejectedValueOnce(new CompletionValidationError('The completion date and time cannot be in the future.', 'outside_working_hours'))
      .mockRejectedValueOnce(new Error('Submission unavailable. Please retry.'));
    await start('apprenticeship'); await screen.findByRole('dialog', { name: correctionName });
    correct('2099-01-15'); finalSubmit();
    expect(await screen.findByRole('alert')).toHaveTextContent('cannot be in the future');
    expect(screen.getByLabelText('Completion date')).toHaveValue('2099-01-15');
    correct(); finalSubmit();
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Submission unavailable'));
    expect(screen.getByLabelText('Completion time')).toHaveValue('14');
    finalSubmit(); await waitFor(() => expect(screen.queryByRole('dialog', { name: correctionName })).toBeNull());
    expect(mocks.submit).toHaveBeenCalledTimes(4);
    expect(mocks.submit.mock.calls.every(call => JSON.stringify(call[3].answers) === '{"1":10}')).toBe(true);
    expect(mocks.start).toHaveBeenCalledOnce();
  });

  it('keeps cohort holidays advisory and sends unchanged UK-local completion values', async () => {
    mocks.submit.mockRejectedValueOnce(new CompletionValidationError('Weekend', 'weekend'));
    await start(); await screen.findByRole('dialog', { name: correctionName }); correct('2026-04-06');
    expect(screen.getByRole('status')).toHaveTextContent('Easter Monday');
    expect(screen.getByRole('button', { name: 'Final Submit' })).toBeEnabled();
    finalSubmit(); await waitFor(() => expect(mocks.submit).toHaveBeenCalledTimes(2));
    expect(mocks.submit.mock.calls[1][3].declaredCompletedAt).toBe('2026-04-06T14:30:00');
  });

  it.each(['Cancel', 'Escape', 'backdrop'] as const)('cancels with %s and retries the same selected answers', async method => {
    mocks.submit.mockRejectedValue(new CompletionValidationError('Weekend', 'weekend'));
    await start(); const dialog = await screen.findByRole('dialog', { name: correctionName });
    await waitFor(() => expect(document.activeElement).toBe(dialog));
    if (method === 'Cancel') fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    else if (method === 'Escape') fireEvent.keyDown(dialog, { key: 'Escape' });
    else fireEvent.click(dialog.parentElement!);
    expect(screen.queryByRole('dialog', { name: correctionName })).toBeNull(); expect(mocks.submit).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    await screen.findByRole('dialog', { name: correctionName });
    expect(mocks.submit).toHaveBeenCalledTimes(2);
    expect(mocks.submit.mock.calls[1][3]).toEqual(mocks.submit.mock.calls[0][3]);
    expect(mocks.start).toHaveBeenCalledOnce();
  });

  it('prevents duplicate final submissions while the canonical request is pending', async () => {
    let resolve: (value: typeof result) => void = () => {};
    mocks.submit.mockRejectedValueOnce(new CompletionValidationError('Weekend', 'weekend'))
      .mockImplementationOnce(() => new Promise(done => { resolve = done; }));
    await start(); await screen.findByRole('dialog', { name: correctionName }); correct();
    const submit = screen.getByRole('button', { name: 'Final Submit' });
    act(() => { fireEvent.click(submit); fireEvent.click(submit); fireEvent.click(submit); });
    await waitFor(() => expect(mocks.submit).toHaveBeenCalledTimes(2)); expect(submit).toBeDisabled();
    await act(async () => resolve(result));
    expect(screen.queryByRole('dialog', { name: correctionName })).toBeNull(); expect(mocks.submit).toHaveBeenCalledTimes(2);
  });

  it('keeps a subsequent canonical time conflict above correction and preserves the declared instant', async () => {
    mocks.submit.mockRejectedValueOnce(new CompletionValidationError('Weekend', 'weekend'))
      .mockRejectedValueOnce(new ActivityTimeConflictError('Previously recorded total changed.', 600));
    await start(); await screen.findByRole('dialog', { name: correctionName }); correct(); finalSubmit();
    const conflict = await screen.findByRole('dialog', { name: 'How should this time count?' });
    if (view === 'Studio') expect(conflict.parentElement).toHaveStyle({ zIndex: 150 });
    fireEvent.click(within(conflict).getByRole('radio', { name: /Record another attempt/ }));
    fireEvent.click(within(conflict).getByRole('button', { name: 'Confirm and submit' }));
    await waitFor(() => expect(mocks.submit).toHaveBeenCalledTimes(3));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: correctionName })).toBeNull());
    expect(mocks.submit.mock.calls[2][3]).toEqual(expect.objectContaining({ declaredCompletedAt: '2026-01-15T14:30:00', retakeTimeChoice: 'retry', retakePreviousSeconds: 600 }));
  });
});
