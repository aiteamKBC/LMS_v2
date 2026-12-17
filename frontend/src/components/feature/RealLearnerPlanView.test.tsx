import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import type { LearnerDetail } from '@/api/learnerDetail';
import { LearnerPlanBody } from './RealLearnerPlanView';

vi.mock('@/hooks/useLearnerWorkspaceAccess', () => ({ useLearnerWorkspaceAccess: () => ({ canProgress: false }) }));
vi.mock('@/api/quizzes', () => ({ fetchQuiz: vi.fn() }));

it.each([0, 17])('shows %i curriculum weeks while retaining the standalone assessment section', count => {
  const detail = {
    modules: ['AI in Marketing'], ksbs: [], components: [], quizAttempts: [],
    week: [...Array.from({ length: count }, (_, index) => ({ module: 'AI in Marketing', moduleId: 'M',
      week: index === 0 ? 'Masterclass' : index === 11 || index === 12 ? 'Reading Week' : `Week ${index + 1}`,
      weekId: `W${index + 1}` })),
      { module: 'AI in Marketing', moduleId: 'M', week: 'Module assessments', weekId: 'quiz-module-assessments::M' }],
  } as unknown as LearnerDetail;
  render(<MemoryRouter><LearnerPlanBody real={detail} loading={false} loadError={null} pageLabel="Training Plan" /></MemoryRouter>);
  expect(screen.getAllByText(new RegExp(`${count} weeks`)).length).toBeGreaterThan(0);
  expect(screen.queryByText(/18 weeks/)).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Module assessments/ })).toBeVisible();
  if (count) {
    expect(screen.getAllByRole('button', { name: /Reading Week/ })).toHaveLength(2);
    expect(screen.getByRole('button', { name: /Masterclass/ })).toBeVisible();
  }
});

it('renders saved historical text, answers, scores and image without a current quiz', () => {
  const detail = {
    modules: ['Module'], week: [{ module: 'Module', week: 'Week 1' }], ksbs: [],
    components: [{ module: 'Module', week: 'Week 1', component: 'Quiz', type: 'quiz',
      componentId: 'Q1', isQuiz: true, quizMeta: { quizId: 7, questions: 1 } }],
    quizAttempts: [{ quizId: 7, componentId: 'Q1', module: 'Module', week: 'Week 1', attempt: 1,
      grade: 0, achievedScore: 0, totalScore: 1, passed: false,
      questions: [{ questionId: 1, questionText: 'Saved question', chosenText: 'Saved choice',
        correctText: 'Saved key', imageUrl: 'https://example.invalid/saved.png', earned: 0, correct: false }] }],
  } as unknown as LearnerDetail;
  render(<MemoryRouter><LearnerPlanBody real={detail} loading={false} loadError={null} pageLabel="History" /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: /Week 1/ }));
  fireEvent.click(screen.getByRole('button', { name: /0%.*Failed/ }));
  expect(screen.getByText(/Saved question/)).toBeVisible();
  expect(screen.getByText(/Saved choice/)).toBeVisible();
  expect(screen.getByText(/Saved key/)).toBeVisible();
  expect(screen.getByAltText('Question diagram')).toHaveAttribute('src', 'https://example.invalid/saved.png');
  expect(screen.getByText(/Attempt 1.*0%.*0\/1/)).toBeVisible();
});
