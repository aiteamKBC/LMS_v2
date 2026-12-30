import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { fetchFreeCourseQuiz, submitFreeCourseQuiz, type FreeCourseQuizData } from '@/api/freeCourses';
import { FreeCourseQuiz } from './FreeCourseQuiz';

vi.mock('@/api/freeCourses', () => ({ fetchFreeCourseQuiz: vi.fn(), submitFreeCourseQuiz: vi.fn() }));
vi.mock('@/components/feature/QuizQuestionInput', () => ({ QuestionInput: () => <div>Question input</div> }));

it('keeps withdrawn history read-only even without a preview prop', async () => {
  vi.mocked(fetchFreeCourseQuiz).mockResolvedValue({ ...quiz, historyOnly: true, questions: [] });
  render(<FreeCourseQuiz kind="commercial" learnerId="19" componentId="COMP" quizId={0} onPassed={vi.fn()} />);
  expect(await screen.findByText('Previous attempts')).toBeVisible();
  expect(screen.getByText(/This learner is withdrawn/)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Submit quiz' })).not.toBeInTheDocument();
});
const quiz: FreeCourseQuizData = {
  id: 7, title: 'Quiz', module: null, programme: null, weekId: null, duration: null, timeUnit: null,
  passingGrade: 80, randomizeQuestions: false, randomizeAnswers: false,
  questions: [{ id: 1, text: 'Question', type: 'single_choice', points: 1, sortOrder: 1, explanation: null, answers: [] }],
  attempts: [{ attemptId: 'historical', grade: 60, passed: false, completed: false, submittedAt: '2026-10-01T12:00:00Z' }],
};
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(fetchFreeCourseQuiz).mockResolvedValue(quiz);
});
it('shows preserved history without replaying it as a submission or completion', async () => {
  const passed = vi.fn();
  render(<FreeCourseQuiz kind="commercial" learnerId="19" componentId="COMP" quizId={7} onPassed={passed} />);
  expect(await screen.findByRole('region', { name: 'Previous quiz attempts' })).toHaveTextContent('60%');
  expect(submitFreeCourseQuiz).not.toHaveBeenCalled();
  expect(passed).not.toHaveBeenCalled();
});
it('keeps the same submission identity after a failed network response', async () => {
  vi.mocked(submitFreeCourseQuiz).mockRejectedValueOnce(new Error('Retry the same submission'))
    .mockResolvedValueOnce({ componentId: 'COMP', grade: 100, passed: true, passingGrade: 80, breakdown: [] });
  const passed = vi.fn();
  render(<FreeCourseQuiz kind="commercial" learnerId="19" componentId="COMP" quizId={7} onPassed={passed} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Submit quiz' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Retry');
  fireEvent.click(screen.getByRole('button', { name: 'Submit quiz' }));
  await waitFor(() => expect(passed).toHaveBeenCalledTimes(1));
  expect(vi.mocked(submitFreeCourseQuiz).mock.calls[0][4]).toBe(vi.mocked(submitFreeCourseQuiz).mock.calls[1][4]);
});
it('keeps staff history read-only', async () => {
  render(<FreeCourseQuiz kind="apprenticeship" learnerId="19" componentId="COMP" quizId={7} onPassed={vi.fn()} readOnly />);
  expect(await screen.findByText('Previous attempts')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Submit quiz' })).not.toBeInTheDocument();
});
it('shows saved results for a completed quiz without allowing another submission', async () => {
  render(<FreeCourseQuiz kind="commercial" learnerId="19" componentId="COMP" quizId={7} onPassed={vi.fn()} readOnly completed />);
  expect(await screen.findByText('Previous attempts')).toBeVisible();
  expect(screen.getByText(/This quiz is complete/)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Submit quiz' })).not.toBeInTheDocument();
  expect(screen.queryByText('Question input')).not.toBeInTheDocument();
  expect(screen.getByRole('region', { name: 'Previous quiz attempts' })).toHaveTextContent('60%');
});

it.each(['commercial', 'apprenticeship'] as const)('shows the saved %s result without an editable form when completed alone is supplied', async kind => {
  vi.mocked(fetchFreeCourseQuiz).mockResolvedValue({ ...quiz, attempts: [
    { attemptId: 'passed-attempt', grade: 90, passed: true, completed: true, submittedAt: '2026-10-01T12:00:00Z' },
  ] });
  const passed = vi.fn();
  render(<FreeCourseQuiz kind={kind} learnerId="19" componentId="COMP" onPassed={passed} completed />);
  const history = await screen.findByRole('region', { name: 'Previous quiz attempts' });
  expect(history).toHaveTextContent('90%');
  expect(history).toHaveTextContent('Passed');
  expect(history.querySelector('time')).toHaveAttribute('dateTime', '2026-10-01T12:00:00Z');
  expect(screen.queryByText('Question input')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Submit quiz|Try again/ })).not.toBeInTheDocument();
  expect(submitFreeCourseQuiz).not.toHaveBeenCalled();
  expect(passed).not.toHaveBeenCalled();
});

it('explains missing attempt details without presenting a new form or inventing a result', async () => {
  vi.mocked(fetchFreeCourseQuiz).mockResolvedValue({ ...quiz, attempts: [] });
  render(<FreeCourseQuiz kind="commercial" learnerId="19" componentId="COMP" onPassed={vi.fn()} completed />);
  expect(await screen.findByText(/no recorded attempt details are available/)).toBeVisible();
  expect(screen.queryByText('Question input')).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: 'Previous quiz attempts' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Submit quiz' })).not.toBeInTheDocument();
  expect(submitFreeCourseQuiz).not.toHaveBeenCalled();
});

it('still allows a failed attempt to start a fresh retry', async () => {
  vi.mocked(submitFreeCourseQuiz).mockResolvedValue({ componentId: 'COMP', grade: 60, passed: false, passingGrade: 80, breakdown: [] });
  render(<FreeCourseQuiz kind="commercial" learnerId="19" componentId="COMP" onPassed={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Submit quiz' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));
  expect(screen.getByText('Question input')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Submit quiz' }));
  await screen.findByRole('button', { name: 'Try again' });
  expect(vi.mocked(submitFreeCourseQuiz).mock.calls[0][4]).not.toBe(vi.mocked(submitFreeCourseQuiz).mock.calls[1][4]);
});
it('does not apply a delayed submission to a different activity', async () => {
  let resolve!: (value: Awaited<ReturnType<typeof submitFreeCourseQuiz>>) => void;
  vi.mocked(submitFreeCourseQuiz).mockReturnValue(new Promise(done => { resolve = done; }));
  const passed = vi.fn();
  const view = render(<FreeCourseQuiz kind="commercial" learnerId="19" componentId="COMP" quizId={7} onPassed={passed} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Submit quiz' }));
  view.rerender(<FreeCourseQuiz kind="commercial" learnerId="19" componentId="OTHER" quizId={8} onPassed={passed} />);
  await screen.findByText('Previous attempts');
  resolve({ componentId: 'COMP', grade: 100, passed: true, passingGrade: 80, breakdown: [] });
  await waitFor(() => expect(screen.getByRole('button', { name: 'Submit quiz' })).toBeEnabled());
  expect(passed).not.toHaveBeenCalled();
});

it('renders historical content without inputs, invented thresholds or write actions', async () => {
  vi.mocked(fetchFreeCourseQuiz).mockResolvedValue({ ...quiz, id: 'history-id', historyOnly: true,
    historicalReview: true, questions: [], attempts: [], passingGrade: null,
    reviewQuestions: [{ id: 'old', text: 'Frozen text', options: [{ text: 'Frozen option' }] }] });
  const passed = vi.fn();
  render(<FreeCourseQuiz kind="commercial" learnerId="19" componentId="history:old" onPassed={passed} />);
  expect(await screen.findByText('No recorded attempt.')).toBeVisible();
  expect(screen.getByText('Historical passing threshold unavailable.')).toBeVisible();
  expect(screen.getByText('Frozen option')).toBeVisible();
  expect(screen.queryByText('Question input')).not.toBeInTheDocument();
  expect(screen.queryByRole('button')).not.toBeInTheDocument();
  expect(submitFreeCourseQuiz).not.toHaveBeenCalled();
  expect(passed).not.toHaveBeenCalled();
});
