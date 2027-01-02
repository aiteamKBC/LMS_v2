import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { StudioQuizRoom } from './StudioQuizRoom';

const mocks = vi.hoisted(() => ({
  account: { id: 7, role: 'learner', subjectType: 'learner', subjectId: 42 },
  detail: vi.fn(), tabDetail: vi.fn(), quiz: vi.fn(), start: vi.fn(), submit: vi.fn(), remember: vi.fn(), reflection: vi.fn(),
}));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: mocks.account }, isInitialized: true }) }));
vi.mock('@/hooks/useLearnerWorkspaceAccess', () => ({ useLearnerWorkspaceAccess: () => ({ canProgress: true }) }));
vi.mock('@/hooks/useComponentAccessWindow', () => ({ useComponentAccessWindow: () => ({ open: true }) }));
vi.mock('@/hooks/useMyLearner', () => ({ rememberLearner: mocks.remember }));
vi.mock('@/api/learnerDetail', () => ({ fetchLearnerDetail: mocks.tabDetail }));
vi.mock('./studioQuizRequirements', () => ({ fetchStudioQuizRequirements: mocks.detail }));
vi.mock('@/api/quizzes', () => ({ fetchQuiz: mocks.quiz, submitQuizAttempt: mocks.submit, generateQuizReading: vi.fn(async () => ({ completed: true, material: { title: 'Saved revision reading', sections: [], keyTakeaways: [] } })), completeQuizReading: vi.fn() }));
vi.mock('@/api/timeTracking', () => ({ startTimeTracking: mocks.start, checkpointTimeTracking: vi.fn() }));
vi.mock('@/api/reflectionSubmission', () => ({ loadLearningReflectionSubmission: mocks.reflection }));

const navigation = { weekHref: '/week', pointHref: '/point', pointLabel: 'Channel choices', eyebrow: 'Quiz', completionHref: '/learner/quiz/commercial/42/17?week=Week%202', previous: { href: '/previous', title: 'Reading' }, next: { href: '/next', title: 'Reflection' } };
const quiz = { id: 17, title: 'Canonical quiz', duration: null, questions: [{ id: 1, text: 'Choose a channel', type: 'single_choice', points: 1, answers: [{ id: 10, text: 'Organic' }, { id: 11, text: 'Paid' }] }] };
const detail = { modules: [], week: [], ksbs: [], quizAttempts: [], components: [
  { componentId: 'OTHER', component: 'Other placement', quizMeta: { quizId: 17 }, week: 'Week 2', reflectionRequired: false },
  { componentId: 'QUIZ', component: 'Canonical quiz', quizMeta: { quizId: 17 }, week: 'Week 2', reflectionRequired: true },
] };
const result = { attempt: { quizId: 17, attempt: 1, grade: 1, passed: true, achievedScore: 1, totalScore: 1, timeTaken: '00:05', verifiedSeconds: 5 }, grade: 1, passed: true, achievedScore: 1, totalScore: 1, earned: 1, possible: 1, breakdown: [] };
function view(kind: 'commercial' | 'apprenticeship' = 'commercial') { return render(<MemoryRouter><StudioQuizRoom kind={kind} learnerId="42" componentId="QUIZ" quizId={17} title="Canonical quiz" navigation={navigation} /></MemoryRouter>); }
beforeEach(() => {
  vi.clearAllMocks(); localStorage.clear();
  mocks.account = { id: 7, role: 'learner', subjectType: 'learner', subjectId: 42 };
  mocks.detail.mockResolvedValue(detail); mocks.quiz.mockResolvedValue(quiz);
  mocks.reflection.mockResolvedValue(null);
  mocks.start.mockResolvedValue({ trackingToken: 'same-token', sessionId: 'same-session', startedAt: new Date().toISOString() });
  mocks.submit.mockResolvedValue(result);
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('Unapproved network request'))));
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

it('uses reference presentation with the canonical answers, confirmation and server result', async () => {
  mocks.quiz.mockResolvedValue({ ...quiz, passingGrade: 70, quizPolicy: { attemptsUsed: 0, attemptLimit: 3, bestGrade: null } });
  mocks.submit.mockResolvedValue({ ...result, grade: .2, achievedScore: 2, totalScore: 10,
    attempt: { ...result.attempt, grade: .2, passed: false, achievedScore: 2, totalScore: 10 } });
  const phase = vi.fn();
  render(<MemoryRouter><StudioQuizRoom kind="commercial" learnerId="42" componentId="QUIZ" quizId={17} title="Canonical quiz" navigation={navigation} presentation="reference" onPhaseChange={phase} /></MemoryRouter>);
  fireEvent.click(await screen.findByRole('button', { name: 'Start Quiz' }));
  expect(screen.getByText('Choose a channel')).toBeVisible();
  fireEvent.click(screen.getByText('Organic'));
  fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
  expect(mocks.submit).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByRole('button', { name: /Finish without reflection/i }));
  expect(await screen.findByText('Not Passed', { exact: true })).toBeVisible();
  expect(screen.getByRole('img', { name: '20%' })).toBeVisible();
  expect(mocks.submit).toHaveBeenCalledOnce();
  expect(mocks.submit).toHaveBeenCalledWith(17, 'commercial', '42', expect.objectContaining({ componentId: 'QUIZ', answers: { '1': 10 } }));
  expect(phase).toHaveBeenLastCalledWith('results');
  expect(screen.queryByText('View saved reflection')).toBeNull();
});

it.each(['commercial', 'apprenticeship'] as const)('keeps %s canonical quiz identity, timing, confirmation and one submission', async kind => {
  view(kind);
  const start = await screen.findByRole('button', { name: 'Start Quiz' });
  expect(mocks.detail).toHaveBeenCalledWith(kind, '42', 'QUIZ', '17');
  expect(mocks.tabDetail).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: 'Back' })).toBeNull();
  vi.useFakeTimers();
  fireEvent.click(start);
  expect(mocks.quiz).toHaveBeenCalledWith(17, kind, '42', 'QUIZ');
  expect(screen.queryByRole('navigation', { name: 'Studio activity navigation' })).toBeNull();
  fireEvent.click(screen.getByText('Organic'));
  act(() => vi.advanceTimersByTime(5000));
  // Stop the activity clock before restoring performance.now's real origin.
  // Otherwise the stop flush counts test-worker startup time as learner time.
  fireEvent.click(screen.getByRole('button', { name: 'Finish Quiz' }));
  vi.useRealTimers();
  expect(mocks.submit).not.toHaveBeenCalled();
  const confirm = await screen.findByRole('button', { name: /Finish without reflection/i });
  fireEvent.click(confirm); fireEvent.click(confirm);
  await screen.findByText('Quiz Passed!');
  expect(mocks.submit).toHaveBeenCalledTimes(1);
  expect(mocks.submit).toHaveBeenCalledWith(17, kind, '42', expect.objectContaining({ componentId: 'QUIZ', answers: { '1': 10 }, timeTakenSeconds: 5, trackingToken: 'same-token', skipReflection: true, week: 'Week 2' }));
  expect(screen.getByRole('navigation', { name: 'Studio activity navigation' })).toBeVisible();
  expect(mocks.remember).not.toHaveBeenCalled();
});

it.each(['staff', 'admin'])('keeps %s preview read-only without changing learner storage', async role => {
  mocks.account = { id: 9, role, subjectType: 'staff', subjectId: 9 };
  localStorage.setItem('learner-sentinel', 'unchanged'); view();
  await waitFor(() => expect(mocks.quiz).toHaveBeenCalled());
  expect(screen.queryByRole('button', { name: 'Start Quiz' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Back to the training plan' })).toBeNull();
  expect(mocks.start).not.toHaveBeenCalled(); expect(mocks.submit).not.toHaveBeenCalled(); expect(mocks.remember).not.toHaveBeenCalled();
  expect(localStorage.getItem('learner-sentinel')).toBe('unchanged');
});

it('refuses a different learner before requesting quiz content', () => {
  mocks.account.subjectId = 99; view();
  expect(screen.getByRole('alert')).toHaveTextContent('not available');
  expect(mocks.quiz).not.toHaveBeenCalled(); expect(mocks.detail).not.toHaveBeenCalled();
});

it('refuses a quiz assigned only through a different component', async () => {
  mocks.detail.mockResolvedValue({ ...detail, components: [detail.components[0]] }); view();
  await screen.findByText(/not assigned/);
  expect(mocks.quiz).not.toHaveBeenCalled(); expect(mocks.start).not.toHaveBeenCalled();
});

it('retries a failed quiz read with the same assigned identities and no real attempt', async () => {
  mocks.quiz.mockRejectedValueOnce(new Error('Loading is taking longer than expected. Please try again.')).mockResolvedValue(quiz);
  view();
  fireEvent.click(await screen.findByRole('button', { name: 'Retry quiz' }));
  await screen.findByRole('button', { name: 'Start Quiz' });
  // Studio waits for the scoped requirements before one question read per try.
  expect(mocks.quiz).toHaveBeenCalledTimes(2);
  expect(mocks.detail).toHaveBeenCalledTimes(2);
  expect(mocks.tabDetail).not.toHaveBeenCalled();
  expect(mocks.quiz).toHaveBeenLastCalledWith(17, 'commercial', '42', 'QUIZ');
  expect(screen.getAllByRole('navigation', { name: 'Studio activity navigation' })).toHaveLength(1);
  expect(screen.getByRole('link', { name: 'All Point activities' })).toHaveAttribute('href', '/point?tab=activities');
  expect(screen.getByRole('link', { name: 'Point Overview' })).toHaveAttribute('href', '/point');
  expect(screen.queryByRole('link', { name: 'Return to Point Overview' })).toBeNull();
  expect(mocks.start).not.toHaveBeenCalled();
  expect(mocks.submit).not.toHaveBeenCalled();
});

it('preserves exhausted attempts and hidden answer feedback without starting again', async () => {
  mocks.quiz.mockResolvedValue({ ...quiz, policyEnabled: true, attemptHistory: false, showCorrectAnswer: false, unavailableReason: 'Attempt limit reached', quizPolicy: { attemptsUsed: 2, attemptLimit: 2, canAttempt: false, bestGrade: .8 } });
  view(); await screen.findByText('Attempt limit reached');
  expect(mocks.start).not.toHaveBeenCalled();
  expect(screen.queryByText('Question Breakdown')).toBeNull();
  expect(screen.queryByText('Organic')).toBeNull();
});

it('restores stored results on a direct mount without a new attempt and offers the canonical retake decision', async () => {
  mocks.detail.mockResolvedValue({ ...detail, quizAttempts: [{ ...result.attempt, componentId: 'QUIZ', questions: [], submittedAt: '2026-12-08T10:00:00Z' }] });
  view(); fireEvent.click(await screen.findByRole('button', { name: /View Result Details/i }));
  await screen.findByText('Quiz Passed!');
  expect(mocks.start).not.toHaveBeenCalled(); expect(mocks.submit).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Retake Quiz' }));
  expect(mocks.start).not.toHaveBeenCalled();
  expect(screen.getByRole('dialog')).toBeVisible();
});

it.each(['commercial', 'apprenticeship'] as const)('preserves a passed low-score %s result without inventing a saved reflection', async kind => {
  mocks.detail.mockResolvedValue({ ...detail, components: [{ ...detail.components[1], reflectionRequired: false }],
    quizAttempts: [{ ...result.attempt, quizId: 17, componentId: 'QUIZ', grade: .1,
      achievedScore: 1, totalScore: 10, passed: true, submittedAt: '2026-12-08T10:00:00Z' }] });
  mocks.quiz.mockResolvedValue({ ...quiz, passingGrade: 0 });
  view(kind);
  await waitFor(() => expect(mocks.reflection).toHaveBeenCalledWith({ learnerKind: kind,
    learnerId: '42', activityType: 'quiz', activityId: 'quiz-17' }, { revalidate: true }));
  await waitFor(() => expect(screen.queryByText('Checking saved reflection…')).not.toBeInTheDocument());
  expect(screen.queryByRole('button', { name: 'View saved reflection' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /View Result Details/i }));
  await screen.findByText('Quiz Passed!');
  expect(mocks.start).not.toHaveBeenCalled(); expect(mocks.submit).not.toHaveBeenCalled();
});
