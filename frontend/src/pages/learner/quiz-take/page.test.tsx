import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import QuizTakePage from './page';
import { CompletionValidationError } from '@/lib/completionValidation';
import { ActivityTimeConflictError } from '@/lib/activityTimeConflict';
import { useState } from 'react';
import { defaultQuizGradeSettings } from '@/lib/quizGradeSettings';

const mocks = vi.hoisted(() => ({
  detail: vi.fn(), quiz: vi.fn(), start: vi.fn(), submit: vi.fn(), checkpoint: vi.fn(),
  generateReading: vi.fn(), completeReading: vi.fn(), loadReflection: vi.fn(), reflectionTimeSeconds: undefined as number | undefined,
}));
vi.mock('@/api/learnerDetail', () => ({ fetchLearnerDetail: mocks.detail }));
vi.mock('@/api/webWeekPoints', () => ({ readWebPointPlan: vi.fn().mockResolvedValue({ weeks: {} }) }));
vi.mock('@/api/quizzes', () => ({
  fetchQuiz: mocks.quiz,
  submitQuizAttempt: mocks.submit,
  generateQuizReading: mocks.generateReading,
  completeQuizReading: mocks.completeReading,
}));
vi.mock('@/api/timeTracking', () => ({ startTimeTracking: mocks.start, checkpointTimeTracking: mocks.checkpoint }));
vi.mock('@/api/reflectionSubmission', () => ({ loadLearningReflectionSubmission: mocks.loadReflection }));
vi.mock('@/hooks/useMyLearner', () => ({ rememberLearner: vi.fn() }));
vi.mock('@/hooks/useLearnerWorkspaceAccess', () => ({ useLearnerWorkspaceAccess: () => ({ canProgress: true }) }));
vi.mock('@/hooks/useComponentAccessWindow', () => ({ useComponentAccessWindow: () => ({ open: true }) }));
vi.mock('@/components/feature/WorkspaceShell', () => ({ WorkspaceShell: ({ children }: { children: React.ReactNode }) => <>{children}</> }));
vi.mock('@/components/feature/ReflectionWindow', () => ({
  ReflectionWindow: ({ onSubmit, onClose }: { onSubmit: (value: { ksbs: string[]; feedback: string; reportedTime: string; timeTakenSeconds?: number }) => void; onClose?: () => void }) => {
    const [feedback, setFeedback] = useState('Reflection');
    return <div>My Learning Evidence and Reflection<textarea aria-label="Reflection draft" value={feedback} onChange={event => setFeedback(event.target.value)} /><button onClick={onClose}>Close reflection</button><button onClick={() => onSubmit({ ksbs: ['K1'], feedback, reportedTime: '1', ...(mocks.reflectionTimeSeconds == null ? {} : { timeTakenSeconds: mocks.reflectionTimeSeconds }) })}>Submit reflection</button></div>;
  },
}));
vi.mock('@/components/feature/ReflectionWindow.helpers', () => ({
  formatClock: (seconds: number) => `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`,
}));
const detail = { modules: [], week: [], ksbs: [], componentProgress: [], videoProgress: [], quizAttempts: [], components: [{ componentId: 'PROGRAMME-Q1', quizMeta: { quizId: 1 }, reflectionRequired: false }] };
function Location() { return <span data-testid="location">{useLocation().pathname}</span>; }
const renderPage = (kind = 'commercial', search = '') => render(<MemoryRouter initialEntries={[`/quiz/${kind}/501/1${search}`]}><Location /><Routes><Route path="/quiz/:kind/:id/:quizId" element={<QuizTakePage />} /></Routes></MemoryRouter>);

describe('quiz requirements loading', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.loadReflection.mockResolvedValue(null);
    mocks.reflectionTimeSeconds = undefined;
    mocks.quiz.mockResolvedValue({ id: 1, title: 'Campaign quiz', questions: [{ id: 1, text: 'Choose an outcome', points: 1, type: 'single_choice', answers: [{ id: 1, text: 'Measured outcome' }] }] });
    mocks.start.mockResolvedValue({ trackingToken: 'test', startedAt: '2026-09-13T00:00:00Z' });
    mocks.submit.mockImplementation(() => new Promise(() => {}));
    mocks.generateReading.mockResolvedValue({
      id: 10, quizId: 1, attempt: 2, completed: false, startedAt: null, completedAt: null,
      timeTaken: null, verifiedSeconds: null,
      material: {
        title: 'Your focused revision reading',
        summary: 'Review the concepts behind your missed questions.',
        sections: [{ heading: 'Core concept', body: 'Read this focused explanation.' }],
        keyTakeaways: ['Apply the concept in context.'],
      },
    });
    mocks.completeReading.mockResolvedValue({
      id: 10, quizId: 1, attempt: 2, completed: true,
      startedAt: '2026-09-13T11:00:00Z', completedAt: '2026-09-13T11:05:00Z',
      timeTaken: '05:00', verifiedSeconds: 300,
      material: {
        title: 'Your focused revision reading',
        summary: 'Review the concepts behind your missed questions.',
        sections: [{ heading: 'Core concept', body: 'Read this focused explanation.' }],
        keyTakeaways: ['Apply the concept in context.'],
      },
    });
  });
  it.each(['commercial', 'apprenticeship'])('shows the %s quiz mappings from the requested module and week', async kind => {
    const mapped = (module: string, week: string, code: string) => ({
      componentId: `COMP-${code}`, quizMeta: { quizId: 1 }, module, week,
      ksbMappings: [{ code, description: `${code} description`, weight: 20, classification: 'main' }],
    });
    mocks.detail.mockResolvedValue({ ...detail, components: [
      mapped('Other', 'Week 2', 'K99'), mapped('Marketing', 'Week 1', 'S99'),
      mapped('Marketing', 'Week 2', 'K1'),
    ] });
    renderPage(kind, '?module=Marketing&week=Week%202');
    const panel = await screen.findByRole('region', { name: 'Mapped KSBs' });
    expect(screen.getByRole('button', { name: 'Back' })).toBeVisible();
    expect(panel).toHaveTextContent('K1 description');
    expect(panel).not.toHaveTextContent(/K99|S99/);
    expect(mocks.start).not.toHaveBeenCalled();
  });

  it.each(['commercial', 'apprenticeship'])('explains exhausted attempts and hides disabled history for %s', async kind => {
    mocks.detail.mockResolvedValue({ ...detail, quizAttempts: [{ quizId: 1, attempt: 2, passed: true, grade: .8 }] });
    mocks.quiz.mockResolvedValue({ ...(await mocks.quiz()), policyEnabled: true, attemptHistory: false,
      unavailableReason: 'You have used all available attempts for this quiz.',
      quizPolicy: { enabled: true, attemptsUsed: 2, attemptLimit: 2, bestGrade: .8, passed: true, canAttempt: false } });
    renderPage(kind);
    expect(await screen.findByText('You have used all available attempts for this quiz.')).toBeVisible();
    expect(screen.getByText(/Attempts used: 2/)).toHaveTextContent('Highest score: 80%');
    expect(screen.queryByRole('button', { name: /View latest result/ })).not.toBeInTheDocument();
    expect(mocks.start).not.toHaveBeenCalled();
  });

  it.each(['default', 'global', 'pagination'])('honours the new %s quiz layout', async quizStyle => {
    mocks.detail.mockResolvedValue(detail);
    const quiz = await mocks.quiz();
    mocks.quiz.mockResolvedValue({ ...quiz, policyEnabled: true, quizStyle,
      questions: [...quiz.questions, { ...quiz.questions[0], id: 2, text: 'Second question' }] });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    expect(screen.getByText('Choose an outcome')).toBeVisible();
    if (quizStyle === 'pagination') {
      expect(screen.queryByText('Second question')).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: /Next/ }));
    }
    expect(screen.getByText('Second question')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Finish Quiz' })).toBeVisible();
  });

  it('keeps the highest grade visible after a lower retake and applies the returned attempt limit', async () => {
    mocks.detail.mockResolvedValue(detail);
    mocks.quiz.mockResolvedValue({ ...(await mocks.quiz()), policyEnabled: true, showCorrectAnswer: false,
      gradeSettings: { ...defaultQuizGradeSettings, resultDisplay: 'grade_percentage' } });
    mocks.submit.mockResolvedValue({
      attempt: { kind: 'quiz', quizId: 1, attempt: 2, passed: false, grade: .5, timeTaken: '00:10', questions: [] },
      breakdown: [{ questionId: 1, questionText: 'Choose an outcome', correct: false, chosenAnswer: 'Measured outcome', correctAnswer: 'Hidden key', earned: 0, possible: 1 }],
      earned: 0, possible: 1, grade: .5, achievedScore: 0, totalScore: 1, passed: false,
      quizPolicy: { enabled: true, attemptsUsed: 2, attemptLimit: 2, bestGrade: .9, passed: true, canAttempt: false,
        unavailableReason: 'You have used all available attempts for this quiz.' },
    });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    expect(await screen.findByText('Quiz Not Passed')).toBeVisible();
    expect(screen.getByText(/Highest score kept:/)).toHaveTextContent('A (90%)');
    expect(screen.getByRole('button', { name: 'Retake Quiz' })).toBeDisabled();
    expect(screen.queryByText('Hidden key')).not.toBeInTheDocument();
  });

  it.each(['inside_quiz', 'separate_tab', 'hidden'] as const)('honours the %s grading scale setting', async coursePageDisplay => {
    mocks.detail.mockResolvedValue(detail);
    mocks.quiz.mockResolvedValue({ ...(await mocks.quiz()), policyEnabled: true,
      gradeSettings: { ...defaultQuizGradeSettings, coursePageDisplay } });
    renderPage();
    await screen.findByRole('button', { name: 'Start Quiz' });
    if (coursePageDisplay === 'hidden') {
      expect(screen.queryByText('Grading scale')).not.toBeInTheDocument();
    } else if (coursePageDisplay === 'separate_tab') {
      fireEvent.click(screen.getByRole('button', { name: 'View grading scale' }));
      expect(screen.getByRole('table')).toHaveTextContent('A+');
      fireEvent.click(screen.getByRole('button', { name: 'Back to quiz overview' }));
      expect(screen.getByRole('button', { name: 'Start Quiz' })).toBeVisible();
    } else {
      fireEvent.click(screen.getAllByText('Grading scale')[0]);
      expect(screen.getByRole('table')).toHaveTextContent('A+');
    }
  });

  it.each(['commercial', 'apprenticeship'])('does not infer a saved reflection from a passed low-score %s attempt', async kind => {
    mocks.detail.mockResolvedValue({ ...detail, quizAttempts: [{ quizId: 1, attempt: 1, passed: true,
      grade: .1, achievedScore: 1, totalScore: 10, submittedAt: '2026-10-01T09:00:00Z' }] });
    mocks.quiz.mockResolvedValue({ ...(await mocks.quiz()), passingGrade: 0 });
    renderPage(kind);
    await waitFor(() => expect(mocks.loadReflection).toHaveBeenCalledWith({ learnerKind: kind,
      learnerId: '501', activityType: 'quiz', activityId: 'quiz-1' }, { revalidate: true }));
    await waitFor(() => expect(screen.queryByText('Checking saved reflection…')).not.toBeInTheDocument());
    expect(screen.queryByRole('button', { name: 'View saved reflection' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /View Result Details/i }));
    expect(await screen.findByText('Quiz Passed!')).toBeVisible();
    expect(mocks.start).not.toHaveBeenCalled();
    expect(mocks.submit).not.toHaveBeenCalled();
  });

  it.each(['commercial', 'apprenticeship'])('reopens the %s quiz reflection using the original quiz submission identity', async kind => {
    mocks.detail.mockResolvedValue({ ...detail, quizAttempts: [{ quizId: 1, attempt: 1, submittedAt: '2026-10-01T09:00:00Z', passed: true }] });
    mocks.loadReflection.mockResolvedValue({ id: 'saved-quiz-reflection', status: 'accepted', learningReflection: 'Saved quiz learning.', coachFeedback: 'Quiz reflection accepted.' });
    renderPage(kind);
    fireEvent.click(await screen.findByRole('button', { name: 'View saved reflection' }));
    expect(await screen.findByText('Saved quiz learning.')).toBeVisible();
    expect(screen.getByText('Quiz reflection accepted.')).toBeVisible();
    expect(mocks.loadReflection).toHaveBeenCalledWith({ learnerKind: kind, learnerId: '501', activityType: 'quiz', activityId: 'quiz-1' }, { revalidate: true });
    expect(mocks.submit).not.toHaveBeenCalled();
    expect(mocks.start).not.toHaveBeenCalled();
  });

  it.each([
    ['commercial', true], ['apprenticeship', true], ['commercial', false], ['apprenticeship', false],
  ] as const)('saves %s quiz answers when rewards are unavailable (previously enabled: %s)', async (kind, rewardTracking) => {
    mocks.detail.mockResolvedValue(detail);
    mocks.start.mockResolvedValue({ sessionId: `quiz-disabled-${kind}-${rewardTracking}`, trackingToken: 'original-token',
      startedAt: '2026-10-01T09:00:00Z', countingMode: 'active_quiz', rewardTracking, persistent: true });
    mocks.checkpoint.mockImplementation(async session => ({ ...session, savedSeconds: 0 }));
    mocks.submit.mockResolvedValue({
      attempt: { kind: 'quiz', quizId: 1, attempt: 1, passed: true, timeTaken: '00:00',
        questions: [], achievedScore: 1, totalScore: 1, submittedAt: '2026-10-01T09:00:00Z' },
      breakdown: [], earned: 1, possible: 1, grade: 1, achievedScore: 1, totalScore: 1, passed: true,
    });
    const request = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response(JSON.stringify({
      code: 'rewards_not_enabled', error: 'Study time could not be confirmed. rewards not enabled.',
    }), { status: 409 }));
    renderPage(kind);
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    expect(await screen.findByText(/Quiz Passed/)).toBeVisible();
    expect(screen.queryByRole('button', { name: /back to training plan/i })).not.toBeInTheDocument();
    expect(screen.getByText('Your time and progress were saved. Study-time points are not enabled for this activity.')).toBeVisible();
    expect(mocks.submit).toHaveBeenCalledWith(1, kind, '501', expect.objectContaining({
      trackingToken: 'original-token', answers: { '1': 1 }, timeTakenSeconds: 0,
    }));
    expect(request).toHaveBeenCalledTimes(rewardTracking ? 1 : 0);
    expect(localStorage.getItem(`kbc-reward-intervals:v1:quiz-disabled-${kind}-${rewardTracking}`)).toBeNull();
    request.mockRestore();
  });

  it('keeps quiz answers and the reward draft if progress saving fails after the policy refusal', async () => {
    mocks.detail.mockResolvedValue(detail);
    mocks.start.mockResolvedValue({ sessionId: 'quiz-retry-disabled', trackingToken: 'original-token',
      startedAt: '2026-10-01T09:00:00Z', countingMode: 'active_quiz', rewardTracking: true });
    mocks.submit.mockRejectedValueOnce(new Error('Quiz could not be saved.'));
    const request = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response(JSON.stringify({ code: 'rewards_not_enabled' }), { status: 409 }));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    expect(await screen.findByText('Quiz could not be saved.')).toBeVisible();
    expect(screen.queryByText(/Your time and progress were saved/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Measured outcome/ })).toBeVisible();
    expect(mocks.submit).toHaveBeenCalledWith(1, 'commercial', '501', expect.objectContaining({ answers: { '1': 1 }, trackingToken: 'original-token' }));
    expect(JSON.parse(localStorage.getItem('kbc-reward-intervals:v1:quiz-retry-disabled')!).inFlight).not.toBeNull();
    request.mockRestore();
  });

  it.each([0.75, null])('keeps allocated quiz hours (%s) separate from its time limit', async hours => {
    mocks.detail.mockResolvedValue({ ...detail, modules: ['Project controls'],
      week: [{ module: 'Project controls', moduleId: 'M1', week: 'Week 1', weekId: 'W1' }], components: [{
      module: 'Project controls', moduleId: 'M1', week: 'Week 1', weekId: 'W1', componentId: 'Q1',
      component: 'Campaign quiz', type: 'quiz', isQuiz: true, expectedOtjh: hours,
      quizMeta: { quizId: 1, questions: 1, duration: 20, timeUnit: 'minutes' },
    }] });
    mocks.quiz.mockResolvedValue({ ...(await mocks.quiz()), duration: 20, timeUnit: 'minutes' });
    renderPage();
    const heading = await screen.findByRole('heading', { name: 'Campaign quiz' });
    if (hours == null) expect(heading.parentElement).not.toHaveTextContent(/Required|Planned time/);
    else expect(heading.parentElement).toHaveTextContent('RequiredPlanned time: 45m');
    expect(screen.getByText('Time limit').parentElement).toHaveTextContent('20 minutes');
    expect(mocks.start).not.toHaveBeenCalled();
  });

  it('waits for the authored reflection requirement before allowing a quick quiz attempt', async () => {
    let resolve!: (value: unknown) => void;
    mocks.detail.mockReturnValue(new Promise(done => { resolve = done; }));
    renderPage();
    await act(async () => {});
    expect(mocks.detail).toHaveBeenCalledWith('commercial', '501', { quizView: true });
    expect(screen.queryByRole('button', { name: 'Start Quiz' })).not.toBeInTheDocument();
    await act(async () => resolve(detail));
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    expect(screen.getByText(/Your current answers will be deleted/)).toBeVisible();
    const refresh = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(refresh);
    expect(refresh.defaultPrevented).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    await act(async () => {});
    expect(mocks.submit).toHaveBeenCalledOnce();
    expect(screen.queryByText('Reflection form')).not.toBeInTheDocument();
  });

  it('keeps quiz answers and the original session when restoring an expired timer', async () => {
    mocks.detail.mockResolvedValue(detail);
    mocks.start.mockResolvedValueOnce({ sessionId: 'old-quiz', trackingToken: 'old', startedAt: '2026-01-01T00:00:00Z', countingMode: 'active_quiz' });
    mocks.checkpoint.mockImplementation(async session => ({ ...session, persistent: true, savedSeconds: 300 }));
    mocks.submit.mockRejectedValueOnce(new Error('The activity timing session has expired. Your answers and timing draft are kept.'));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: /Finish/ }));
    fireEvent.click(await screen.findByRole('button', { name: 'Restore saved time' }));
    await screen.findByText(/Your time has been restored/);
    const archive = JSON.parse(localStorage.getItem('learner_quiz_timer:v1:commercial:501:1:expired:old-quiz')!);
    expect(archive.session.trackingToken).toBe('old');
    expect(archive.answers.answers).toEqual({ '1': 1 });
    fireEvent.click(screen.getByRole('button', { name: /Finish/ }));
    await act(async () => {});
    expect(mocks.submit).toHaveBeenLastCalledWith(1, 'commercial', '501', expect.objectContaining({ trackingToken: 'old', answers: { '1': 1 }, timeTakenSeconds: 300 }));
    expect(mocks.start).toHaveBeenCalledTimes(1);
  });

  it('retains verified previous completion and links the original result without creating an attempt', async () => {
    mocks.detail.mockResolvedValue({ ...detail, modules: ['Module'],
      week: [{ moduleId: 'M', module: 'Module', weekId: 'W', week: 'Week 1' }],
      components: [{ ...detail.components[0], componentId: 'C1', component: 'Campaign quiz', type: 'quiz', isQuiz: true,
        moduleId: 'M', module: 'Module', weekId: 'W', week: 'Week 1', previousLearning: {
          courseRef: 'legacy:50', activityId: 'catalogue:50:quiz:7', sourceActivityId: 7, catalogueKind: 'quiz', completed: true,
        } }],
    });
    renderPage();
    expect(await screen.findByText(/Completed in previous learning/)).toBeVisible();
    expect(screen.getByRole('link', { name: 'View original record' })).toHaveAttribute('href',
      '/learner/my-learning/commercial/501?subject=legacy%3A50&activity=catalogue%3A50%3Aquiz%3A7');
    expect(mocks.start).not.toHaveBeenCalled();
    expect(mocks.submit).not.toHaveBeenCalled();
    expect(screen.queryByText('Latest result')).not.toBeInTheDocument();
  });

  it('shows the real book image when taking an image matching question', async () => {
    const imageUrl = 'data:image/webp;base64,UklGRg==';
    mocks.detail.mockResolvedValue(detail);
    mocks.quiz.mockResolvedValue({ id: 1, title: 'Book quiz', questions: [{
      id: 1, text: 'Match each promotion', points: 1, type: 'image_matching',
      answers: [{ id: 10, text: 'Image A', left: 'Image A', imageUrl }],
      rightOptions: ['Brand awareness'],
    }] });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    const image = await screen.findByRole('img', { name: 'Image A' });
    expect(image).toHaveAttribute('src', imageUrl);
    expect(image).toHaveClass('object-contain');
  });
  it('offers retry when learner requirements fail instead of guessing the completion flow', async () => {
    mocks.detail.mockRejectedValueOnce(new Error('Requirements unavailable')).mockResolvedValue(detail);
    renderPage();
    expect(await screen.findByText('Requirements unavailable')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Start Quiz' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry quiz' }));
    expect(await screen.findByRole('button', { name: 'Start Quiz' })).toBeEnabled();
  });

  it('shows the diagram during the attempt and in the submitted answer review', async () => {
    mocks.detail.mockResolvedValue(detail);
    const imageUrl = 'data:image/png;base64,ZGlhZ3JhbQ==';
    mocks.quiz.mockResolvedValue({ id: 1, title: 'Diagram quiz', questions: [{ id: 1, text: 'Read the diagram', imageUrl, points: 1, type: 'true_false', answers: [{ id: 1, text: 'True' }, { id: 2, text: 'False' }] }] });
    mocks.submit.mockResolvedValue({ passed: true, achievedScore: 1, totalScore: 1, grade: 1, earned: 1, possible: 1,
      attempt: { attempt: 1 }, breakdown: [{ questionId: 1, questionText: 'Read the diagram', imageUrl, correct: true, earned: 1, possible: 1, chosenAnswer: 'True' }] });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    expect(screen.getByAltText('Question diagram')).toHaveAttribute('src', imageUrl);
    fireEvent.click(screen.getByRole('button', { name: /True/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    await screen.findByText('Question Breakdown');
    expect(screen.getByAltText('Question diagram')).toHaveAttribute('src', imageUrl);
  });

  it('keeps the stored question, answers and score when the live quiz changes', async () => {
    mocks.detail.mockResolvedValue({ ...detail, quizAttempts: [{
      quizId: 1, attempt: 1, grade: 1, achievedScore: 1, totalScore: 1, passed: true,
      questions: [{ questionId: 90, questionText: 'Original question', type: 'single_choice', possible: 2,
        earned: 2, correct: true, chosenText: 'Original answer', correctText: 'Original answer' }],
    }] });
    mocks.quiz.mockResolvedValue({ id: 1, title: 'Quiz', questions: [{ id: 91, text: 'New unrelated question', type: 'single_choice', points: 10, answers: [] }] });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /View Result Details/ }));
    expect(await screen.findByText(/Original question/)).toBeVisible();
    expect(screen.getByText('Original answer')).toBeVisible();
    expect(screen.queryByText(/New unrelated question/)).not.toBeInTheDocument();
    expect(mocks.submit).not.toHaveBeenCalled();
  });

  it('blocks new attempts with an invalid key while preserving access to previous results', async () => {
    mocks.detail.mockResolvedValue({ ...detail, quizAttempts: [{ quizId: 1, attempt: 1, grade: 0, achievedScore: 0, totalScore: 1, passed: false, questions: [] }] });
    mocks.quiz.mockResolvedValue({ id: 1, title: 'Quiz', unavailableReason: 'This quiz needs its answer key reviewed.', questions: [{ id: 1, text: 'Q', type: 'single_choice', points: 1, answers: [] }] });
    renderPage();
    expect(await screen.findByRole('alert')).toHaveTextContent('answer key reviewed');
    expect(screen.getByRole('button', { name: /Retake Quiz/ })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: /View Result Details/ }));
    expect(await screen.findByText('Quiz Not Passed')).toBeVisible();
    expect(mocks.start).not.toHaveBeenCalled();
  });

  it('shows the quiz attempt moved onto this component, keeping its original answers and revision quiz', async () => {
    mocks.detail.mockResolvedValue({ ...detail,
      components: [{ ...detail.components[0], componentId: 'COMP-JOINING' }],
      quizAttempts: [{ quizId: 99, componentId: 'COMP-JOINING', attempt: 2,
        grade: 1, achievedScore: 1, totalScore: 1, passed: true, timeTaken: '01:08',
        questions: [{ questionId: 1, questionText: 'Original shifted question', type: 'single_choice',
          possible: 2, earned: 2, correct: true, chosenText: 'Original answer', correctText: 'Original answer' }],
      }],
    });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /View Result Details/ }));
    expect(await screen.findByText(/Original shifted question/)).toBeVisible();
    expect(screen.getByText('Original answer')).toBeVisible();
    expect(screen.queryByText(/Choose an outcome/)).not.toBeInTheDocument();
    expect(mocks.generateReading).toHaveBeenCalledWith(99, 'commercial', '501', 2);
    expect(mocks.submit).not.toHaveBeenCalled();
  });

  it('renders original labels, image and score for the same quiz after curriculum edits', async () => {
    mocks.detail.mockResolvedValue({ ...detail, quizAttempts: [{ quizId: 1, attempt: 1,
      grade: 0, achievedScore: 0, totalScore: 1, passed: false,
      questions: [{ questionId: 1, questionText: 'Saved question', type: 'single_choice',
        imageUrl: 'https://example.invalid/saved.png', possible: 2, earned: 0, correct: false,
        chosenText: 'Saved choice', correctText: 'Saved key' }],
    }] });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /View Result Details/ }));
    expect(await screen.findByText(/Saved question/)).toBeVisible();
    expect(screen.getByText('Saved choice')).toBeVisible();
    expect(screen.getByText('Saved key')).toBeVisible();
    expect(screen.getByAltText('Question diagram')).toHaveAttribute('src', 'https://example.invalid/saved.png');
    expect(screen.queryByText(/Choose an outcome/)).not.toBeInTheDocument();
    expect(mocks.submit).not.toHaveBeenCalled();
  });

  it('does not use another component history for the new quiz', async () => {
    mocks.detail.mockResolvedValue({ ...detail,
      components: [{ ...detail.components[0], componentId: 'COMP-JOINING' }],
      quizAttempts: [{ quizId: 99, componentId: 'COMP-OTHER', attempt: 1, grade: 1, passed: true }],
    });
    renderPage();
    expect(await screen.findByRole('button', { name: 'Start Quiz' })).toBeVisible();
    expect(screen.queryByRole('button', { name: /View Result Details/ })).not.toBeInTheDocument();
  });

  it('does not borrow current quiz answers for a shifted attempt without a question snapshot', async () => {
    mocks.detail.mockResolvedValue({ ...detail,
      components: [{ ...detail.components[0], componentId: 'COMP-JOINING' }],
      quizAttempts: [{ quizId: 99, componentId: 'COMP-JOINING', attempt: 1, grade: 1, passed: true,
        questions: [{ questionId: 1, chosenAnswerId: 1, correctAnswerId: 1, correct: true, earned: 1 }],
      }],
    });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /View Result Details/ }));
    expect(await screen.findByText(/Question no longer available/)).toBeVisible();
    expect(screen.queryByText(/Measured outcome/)).not.toBeInTheDocument();
  });

  it('offers the existing reflection page or a no-reflection quiz submission', async () => {
    mocks.detail.mockResolvedValue({
      ...detail,
      modules: ['Campaigns'],
      week: [{ module: 'Campaigns', week: 'Week 1' }],
      components: [
        { module: 'Campaigns', week: 'Week 1', component: 'Campaign quiz', componentId: 'QUIZ-COMP', type: 'quiz', isQuiz: true, quizMeta: { quizId: 1, questions: 1 }, reflectionRequired: true },
      ],
    });
    mocks.submit.mockResolvedValue({
      attempt: {
        kind: 'quiz', quizId: 1, attempt: 1, grade: 1, achievedScore: 1, totalScore: 1,
        passed: true, questions: [], startedAt: '2026-09-26T12:00:00Z',
        submittedAt: '2026-09-26T12:01:00Z', timeTaken: '01:00',
        timeTrackingSource: 'signed', claimedSeconds: 60, serverSessionSeconds: 60, verifiedSeconds: 60,
      },
      breakdown: [], earned: 1, possible: 1, grade: 1, achievedScore: 1, totalScore: 1, passed: true,
    });
    const firstView = renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    const choiceDialog = await screen.findByRole('dialog', { name: 'Do you want to complete a reflection?' });
    expect(choiceDialog).toBeVisible();
    expect(choiceDialog.parentElement).toHaveClass('fixed', 'inset-0', 'z-[100]');
    expect(choiceDialog.previousElementSibling).toHaveClass('absolute', 'inset-0', 'bg-black/40', 'backdrop-blur-[3px]');
    expect(screen.getByRole('button', { name: /Measured outcome/ })).toBeVisible();
    expect(mocks.submit).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Yes, add reflection' }));
    expect(screen.getByText('My Learning Evidence and Reflection')).toBeVisible();
    expect(screen.queryByText('Before we finish…')).not.toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent('/quiz/commercial/501/1');
    fireEvent.click(screen.getByRole('button', { name: 'Close reflection' }));
    expect(screen.queryByText('My Learning Evidence and Reflection')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Measured outcome/ })).toBeVisible();
    expect(mocks.submit).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Yes, add reflection' }));
    fireEvent.click(screen.getByRole('button', { name: 'Submit reflection' }));
    expect(mocks.submit).toHaveBeenCalledOnce();

    firstView.unmount();
    mocks.submit.mockClear();
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    fireEvent.click(await screen.findByRole('button', { name: 'No, finish without reflection' }));
    expect(mocks.submit).toHaveBeenCalledWith(1, 'commercial', '501', expect.objectContaining({
      feedback: '', ksbs: [], reportedTime: '', skipReflection: true,
    }));
    expect(await screen.findByText(/Quiz Passed/)).toBeVisible();
  });

  it('passes corrected reflection time to quiz completion', async () => {
    mocks.detail.mockResolvedValue({ ...detail, components: [{ componentId: 'PROGRAMME-Q1', quizMeta: { quizId: 1 }, reflectionRequired: true }] });
    mocks.reflectionTimeSeconds = 120;
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Yes, add reflection' }));
    fireEvent.click(screen.getByRole('button', { name: 'Submit reflection' }));
    expect(mocks.submit).toHaveBeenCalledWith(1, 'commercial', '501', expect.objectContaining({ timeTakenSeconds: 120 }));
  });

  it.each(['correct', 'add', 'retry'] as const)('reconfirms %s with server time and preserves the answers, reflection and session', async mode => {
    mocks.detail.mockResolvedValue({ ...detail, components: [{ componentId: 'PROGRAMME-Q1', quizMeta: { quizId: 1 }, reflectionRequired: true }] });
    mocks.reflectionTimeSeconds = 120;
    mocks.submit.mockRejectedValueOnce(new ActivityTimeConflictError('Review the updated time. Your answers and reflection are kept.', 600))
      .mockResolvedValue({ passed: true, achievedScore: 1, totalScore: 1, grade: 1, earned: 1, possible: 1,
        breakdown: [], attempt: { attempt: 2, passed: true, grade: 1, timeTaken: '02:00' } });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Yes, add reflection' }));
    fireEvent.change(screen.getByLabelText('Reflection draft'), { target: { value: 'My saved reflection draft' } });
    fireEvent.click(screen.getByRole('button', { name: 'Submit reflection' }));
    const dialog = await screen.findByRole('dialog', { name: 'How should this time count?' });
    expect(dialog).toHaveTextContent('10:00');
    expect(within(dialog).getByRole('button', { name: 'Confirm and submit' })).toBeDisabled();
    expect(screen.getByLabelText('Reflection draft')).toHaveValue('My saved reflection draft');
    expect(mocks.submit).toHaveBeenCalledOnce();
    const original = mocks.submit.mock.calls[0][3];
    fireEvent.click(within(dialog).getByRole('radio', { name: mode === 'correct' ? /^Correct recorded time/ : mode === 'add' ? /^Add more learning time/ : /^Record another attempt/ }));
    if (mode === 'correct') fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: 'Correcting the previous duration.' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm and submit' }));
    await screen.findByText(/Quiz Passed/);
    expect(mocks.submit).toHaveBeenCalledTimes(2);
    expect(mocks.submit.mock.calls[1][3]).toEqual({ ...original, retakeTimeChoice: mode,
      retakePreviousSeconds: 600, retakeTimeReason: mode === 'correct' ? 'Correcting the previous duration.' : '' });
    expect(mocks.start).toHaveBeenCalledOnce();
    expect(mocks.detail).toHaveBeenCalledOnce();
  });

  it('can cancel a time conflict and keep editing the same reflection', async () => {
    mocks.detail.mockResolvedValue({ ...detail, components: [{ componentId: 'PROGRAMME-Q1', quizMeta: { quizId: 1 }, reflectionRequired: true }] });
    mocks.submit.mockRejectedValue(new ActivityTimeConflictError('Review the updated time.', 600));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Yes, add reflection' }));
    fireEvent.change(screen.getByLabelText('Reflection draft'), { target: { value: 'Keep my draft' } });
    fireEvent.click(screen.getByRole('button', { name: 'Submit reflection' }));
    const dialog = await screen.findByRole('dialog', { name: 'How should this time count?' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.getByLabelText('Reflection draft')).toHaveValue('Keep my draft');
    expect(mocks.submit).toHaveBeenCalledOnce();
    expect(mocks.start).toHaveBeenCalledOnce();
    expect(screen.queryByRole('dialog', { name: 'How should this time count?' })).not.toBeInTheDocument();
  });

  it('requires another confirmation if time changes again and preserves the no-reflection choice', async () => {
    mocks.detail.mockResolvedValue({ ...detail, components: [{ componentId: 'PROGRAMME-Q1', quizMeta: { quizId: 1 }, reflectionRequired: true }] });
    mocks.submit.mockRejectedValueOnce(new ActivityTimeConflictError('Review the updated time.', 600))
      .mockRejectedValueOnce(new ActivityTimeConflictError('Review the updated time.', 900))
      .mockResolvedValue({ passed: true, achievedScore: 1, totalScore: 1, grade: 1, earned: 1, possible: 1,
        breakdown: [], attempt: { attempt: 2, passed: true, grade: 1, timeTaken: '02:00' } });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    fireEvent.click(await screen.findByRole('button', { name: 'No, finish without reflection' }));
    for (const [index, clock] of ['10:00', '15:00'].entries()) {
      const dialog = await screen.findByRole('dialog', { name: 'How should this time count?' });
      expect(dialog).toHaveTextContent(clock);
      expect(mocks.submit).toHaveBeenCalledTimes(index + 1);
      expect(within(dialog).getByRole('button', { name: 'Confirm and submit' })).toBeDisabled();
      fireEvent.click(within(dialog).getByRole('radio', { name: /^Record another attempt/ }));
      fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm and submit' }));
    }
    await screen.findByText(/Quiz Passed/);
    expect(mocks.submit.mock.calls[2][3]).toEqual({ ...mocks.submit.mock.calls[0][3],
      retakeTimeChoice: 'retry', retakePreviousSeconds: 900, retakeTimeReason: '' });
    expect(mocks.submit.mock.calls[2][3].skipReflection).toBe(true);
    expect(mocks.start).toHaveBeenCalledOnce();
  });

  it('keeps quiz answers and reflection while reducing an addition from nine hours to eight', async () => {
    mocks.detail.mockResolvedValue({ ...detail, components: [{ componentId: 'PROGRAMME-Q1', quizMeta: { quizId: 1 }, reflectionRequired: true }],
      quizAttempts: [{ kind: 'quiz', quizId: 1, passed: true, grade: 1, questions: [], attempt: 1,
        claimedSeconds: 21600, verifiedSeconds: 10, timeTrackingSource: 'signed:input',
        submittedAt: '2026-10-01T10:00:00Z', timeTaken: '360:00' }] });
    mocks.reflectionTimeSeconds = 10800;
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /Retake Quiz/ }));
    fireEvent.click(screen.getByRole('radio', { name: /^Add more learning time/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Yes, add reflection' }));
    fireEvent.click(screen.getByRole('button', { name: 'Submit reflection' }));
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('make 9 hours');
    expect(mocks.submit).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Edit time and try again' }));
    expect(screen.getByText('My Learning Evidence and Reflection')).toBeVisible();
    mocks.reflectionTimeSeconds = 7200;
    fireEvent.click(screen.getByRole('button', { name: 'Submit reflection' }));
    await waitFor(() => expect(mocks.submit).toHaveBeenCalledWith(1, 'commercial', '501', expect.objectContaining({
      retakeTimeChoice: 'add', retakePreviousSeconds: 21600, timeTakenSeconds: 7200, timeEntrySource: 'input', feedback: 'Reflection',
      answers: { '1': 1 },
    })));
  });

  it('rechecks the eight-hour limit against refreshed time without losing the reflection', async () => {
    mocks.detail.mockResolvedValue({ ...detail, components: [{ componentId: 'PROGRAMME-Q1', quizMeta: { quizId: 1 }, reflectionRequired: true }] });
    mocks.reflectionTimeSeconds = 10800;
    mocks.submit.mockRejectedValueOnce(new ActivityTimeConflictError('Review the updated time.', 21600));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Yes, add reflection' }));
    fireEvent.change(screen.getByLabelText('Reflection draft'), { target: { value: 'Retain this evidence' } });
    fireEvent.click(screen.getByRole('button', { name: 'Submit reflection' }));
    const dialog = await screen.findByRole('dialog', { name: 'How should this time count?' });
    fireEvent.click(within(dialog).getByRole('radio', { name: /^Add more learning time/ }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm and submit' }));
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('make 9 hours');
    expect(mocks.submit).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('button', { name: 'Edit time and try again' }));
    expect(screen.getByLabelText('Reflection draft')).toHaveValue('Retain this evidence');
    mocks.reflectionTimeSeconds = 7200;
    fireEvent.click(screen.getByRole('button', { name: 'Submit reflection' }));
    await waitFor(() => expect(mocks.submit).toHaveBeenCalledTimes(2));
    expect(mocks.submit.mock.calls[1][3]).toEqual(expect.objectContaining({ retakeTimeChoice: 'add',
      retakePreviousSeconds: 21600, timeTakenSeconds: 7200, feedback: 'Retain this evidence', answers: { '1': 1 } }));
  });

  it('keeps reflection optional for tutor-validated quizzes', async () => {
    mocks.detail.mockResolvedValue({
      ...detail,
      components: [{ componentId: 'PROGRAMME-Q1', quizMeta: { quizId: 1 }, reflectionRequired: true, tutorValidationRequired: true }],
    });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    expect(await screen.findByRole('dialog', { name: 'Do you want to complete a reflection?' })).toBeVisible();
    expect(screen.queryByText('Reflection form')).not.toBeInTheDocument();
  });

  it('restores the latest saved result and keeps a separate retake action after refresh', async () => {
    mocks.detail.mockResolvedValue({
      ...detail,
      quizAttempts: [{
        kind: 'quiz',
        quizId: 1,
        attempt: 2,
        grade: 0,
        achievedScore: 0,
        totalScore: 1,
        passed: false,
        questions: [{ questionId: 1, earned: 0, correct: false, chosenAnswerId: 1, correctAnswerId: [2] }],
        startedAt: '2026-09-13T10:00:00Z',
        submittedAt: '2026-09-13T10:05:00Z',
        timeTaken: '05:00',
      }],
    });
    mocks.quiz.mockResolvedValue({
      id: 1,
      title: 'Campaign quiz',
      questions: [{
        id: 1,
        text: 'Choose an outcome',
        points: 1,
        type: 'single_choice',
        answers: [{ id: 1, text: 'Measured outcome' }, { id: 2, text: 'Business outcome' }],
      }],
    });

    renderPage();

    expect(await screen.findByText('0% · Not passed')).toBeVisible();
    expect(screen.getByText('Attempt 2 · 0/1 correct · 05:00')).toBeVisible();
    expect(screen.getByRole('button', { name: /View Result Details/ })).toBeEnabled();
    expect(screen.getByRole('button', { name: /Retake Quiz/ })).toBeEnabled();

    fireEvent.click(screen.getByRole('button', { name: /View Result Details/ }));
    expect(await screen.findByText('Quiz Not Passed')).toBeVisible();
    expect(screen.getByText('Measured outcome')).toBeVisible();
    expect(screen.getByText('Business outcome')).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: /Retake Quiz/ }));
    expect(mocks.start).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('radio', { name: /^Record another attempt/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
    expect(mocks.start).toHaveBeenCalledOnce();
    expect(await screen.findByRole('button', { name: 'Finish Quiz' })).toBeVisible();
    mocks.submit.mockResolvedValue({ passed: true, achievedScore: 1, totalScore: 1,
      breakdown: [], attempt: { attempt: 3 } });
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    await act(async () => {});
    expect(mocks.submit).toHaveBeenCalledWith(1, 'commercial', '501', expect.objectContaining({ retakeTimeChoice: 'retry', retakePreviousSeconds: 0 }));
  });

  it('starts signed timing when the AI reading opens and records it once on finish', async () => {
    mocks.detail.mockResolvedValue({
      ...detail,
      quizAttempts: [{
        kind: 'quiz', quizId: 1, attempt: 2, grade: 0, achievedScore: 0, totalScore: 1,
        passed: false, questions: [], startedAt: '2026-09-13T10:00:00Z',
        submittedAt: '2026-09-13T10:05:00Z', timeTaken: '05:00',
      }],
    });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /View Result Details/ }));

    const openReading = await screen.findByRole('button', { name: /Open Reading & Start Time/ });
    fireEvent.click(openReading);
    const activeReadingTime = await screen.findByText('Active reading time');
    expect(activeReadingTime).toBeVisible();
    expect(activeReadingTime.parentElement?.textContent).toContain('05:00');
    expect(mocks.start).toHaveBeenCalledWith(
      'component', 'quiz-reading:1:2', 'commercial', '501', 'visible_page',
    );

    fireEvent.click(screen.getByRole('button', { name: /Finish Reading & Add Actual Time/ }));
    expect(await screen.findByRole('dialog', { name: 'Confirm reading completion?' })).toBeVisible();
    expect(screen.getByText('AI Assessted learning')).toBeVisible();
    const stoppedTimer = screen.getByRole('button', { name: /Timer/ }).textContent;
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 1100)); });
    expect(screen.getByRole('button', { name: /Timer/ }).textContent).toBe(stoppedTimer);
    fireEvent.click(screen.getByRole('button', { name: /Input/ }));
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Reading time (minutes)' }), { target: { value: '2.5' } });
    expect(screen.getByText('07:30')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
    expect(mocks.completeReading).not.toHaveBeenCalled();
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('2 minutes and 30 seconds');
    fireEvent.click(screen.getByRole('button', { name: 'Confirm time' }));
    expect(await screen.findByText(/05:00 added to actual time/)).toBeVisible();
    expect(mocks.completeReading).toHaveBeenCalledWith(1, 'commercial', '501', 2, 'test', 150, 'manual');
  });
});

describe('quiz submit working rules', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.detail.mockResolvedValue(detail);
    mocks.quiz.mockResolvedValue({ id: 1, title: 'Campaign quiz', questions: [{ id: 1, text: 'Choose an outcome', points: 1, type: 'single_choice', answers: [{ id: 1, text: 'Measured outcome' }] }] });
    mocks.start.mockResolvedValue({ trackingToken: 'test', startedAt: '2026-09-13T00:00:00Z' });
  });

  const answerAndFinish = async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
    fireEvent.click(screen.getByRole('button', { name: /Measured outcome/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
    await act(async () => {});
  };

  it('opens the completion dialog and re-posts the same answers when the Submit click is refused', async () => {
    mocks.submit
      .mockRejectedValueOnce(new CompletionValidationError('Saturday is not a working day.', 'weekend', ''))
      .mockResolvedValue({ passed: true, achievedScore: 1, totalScore: 1, breakdown: [], attempt: { attempt: 1 } });

    await answerAndFinish();

    // Nothing was completed: the learner is asked for a working instant.
    expect(await screen.findByText('Please review your completion date and time')).toBeVisible();
    expect(screen.getByText(/Reason:/)).toBeVisible();

    fireEvent.change(screen.getByLabelText('Completion date'), { target: { value: '2026-01-15' } });
    fireEvent.change(screen.getByLabelText('Completion time'), { target: { value: '14' } });
    fireEvent.change(screen.getByLabelText('Completion minutes'), { target: { value: '30' } });
    fireEvent.click(screen.getByRole('button', { name: 'Final Submit' }));
    await act(async () => {});

    expect(mocks.submit).toHaveBeenCalledTimes(2);
    const [first, second] = mocks.submit.mock.calls.map(call => call[3]);
    // The answers and the frozen timer go back unchanged, so the attempt
    // grades to exactly the score the refused click would have produced.
    expect(second.answers).toEqual(first.answers);
    expect(second.timeTakenSeconds).toBe(first.timeTakenSeconds);
    expect(second.trackingToken).toBe(first.trackingToken);
    expect(second.declaredCompletedAt).toBe('2026-01-15T14:30:00');
    expect(screen.queryByText('Please review your completion date and time')).not.toBeInTheDocument();
  });

  it('keeps the dialog open and shows the server reason when the declared instant is also refused', async () => {
    mocks.submit
      .mockRejectedValueOnce(new CompletionValidationError('Sunday is not a working day.', 'weekend', ''))
      .mockRejectedValueOnce(new CompletionValidationError('Outside official working hours.', 'outside_working_hours', ''));

    await answerAndFinish();
    fireEvent.change(await screen.findByLabelText('Completion date'), { target: { value: '2026-01-15' } });
    fireEvent.change(screen.getByLabelText('Completion time'), { target: { value: '14' } });
    fireEvent.change(screen.getByLabelText('Completion minutes'), { target: { value: '30' } });
    fireEvent.click(screen.getByRole('button', { name: 'Final Submit' }));
    await act(async () => {});

    expect(screen.getByText('Please review your completion date and time')).toBeVisible();
    expect(screen.getByRole('alert')).toHaveTextContent('Outside official working hours.');
  });

  it('a valid Submit completes with no dialog and no declared instant', async () => {
    mocks.submit.mockResolvedValue({ passed: true, achievedScore: 1, totalScore: 1, breakdown: [], attempt: { attempt: 1 } });

    await answerAndFinish();

    expect(screen.queryByText('Please review your completion date and time')).not.toBeInTheDocument();
    expect(mocks.submit.mock.calls[0][3].declaredCompletedAt).toBeUndefined();
  });

  it('preserves the declared completion date when reconfirming a time conflict', async () => {
    mocks.submit.mockRejectedValueOnce(new CompletionValidationError('Sunday is not a working day.', 'weekend'))
      .mockRejectedValueOnce(new ActivityTimeConflictError('Review the updated time.', 600))
      .mockResolvedValue({ passed: true, achievedScore: 1, totalScore: 1, breakdown: [], attempt: { attempt: 1, passed: true } });
    await answerAndFinish();
    fireEvent.change(await screen.findByLabelText('Completion date'), { target: { value: '2026-01-15' } });
    fireEvent.change(screen.getByLabelText('Completion time'), { target: { value: '14' } });
    fireEvent.change(screen.getByLabelText('Completion minutes'), { target: { value: '30' } });
    fireEvent.click(screen.getByRole('button', { name: 'Final Submit' }));
    const dialog = await screen.findByRole('dialog', { name: 'How should this time count?' });
    expect(screen.getByLabelText('Completion date')).toHaveValue('2026-01-15');
    expect(mocks.submit).toHaveBeenCalledTimes(2);
    fireEvent.click(within(dialog).getByRole('radio', { name: /^Record another attempt/ }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm and submit' }));
    await screen.findByText(/Quiz Passed/);
    expect(mocks.submit.mock.calls[2][3]).toEqual({ ...mocks.submit.mock.calls[1][3],
      retakeTimeChoice: 'retry', retakePreviousSeconds: 600, retakeTimeReason: '' });
    expect(mocks.submit.mock.calls[2][3].declaredCompletedAt).toBe('2026-01-15T14:30:00');
    expect(mocks.start).toHaveBeenCalledOnce();
  });

  it('keeps a non-calendar save failure visible inside the completion dialog', async () => {
    mocks.submit
      .mockRejectedValueOnce(new CompletionValidationError('Sunday is not a working day.', 'weekend'))
      .mockRejectedValueOnce(new Error('The saved activity time changed. Reload the activity and choose again. Your answers are kept.'));
    await answerAndFinish();
    const dialog = await screen.findByRole('dialog', { name: /review your completion date and time/i });
    fireEvent.change(within(dialog).getByLabelText('Completion date'), { target: { value: '2026-10-30' } });
    fireEvent.change(within(dialog).getByLabelText('Completion time'), { target: { value: '09' } });
    fireEvent.change(within(dialog).getByLabelText('Completion minutes'), { target: { value: '16' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Final Submit' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('The saved activity time changed.');
    expect(within(dialog).getByLabelText('Completion date')).toHaveValue('2026-10-30');
    expect(within(dialog).getByLabelText('Completion time')).toHaveValue('09');
    expect(within(dialog).getByLabelText('Completion minutes')).toHaveValue('16');
  });
});
