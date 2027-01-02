import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useMyLearningModule, type MyLearningModule } from '@/api/myLearning';
import { PresentedActivitySidebar } from './PresentedActivitySidebar';
import type { ActivitySidebarProps } from './ActivitySidebar';

vi.mock('@/api/myLearning', () => ({ useMyLearningModule: vi.fn() }));
vi.mock('@/hooks/useWebPointPlan', () => ({ useWebPointPlan: () => ({ data: null, error: '' }) }));
vi.mock('@/hooks/useLiveLearnerRead', () => ({ useLiveLearnerRead: () => ({ data: null }) }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });
beforeEach(() => vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Unexpected network request'); })));
afterEach(() => vi.unstubAllGlobals());

const reading = { componentId: 'R', moduleId: 'M', weekId: 'W1', title: 'Core reading', type: 'reading', expectedOtjh: 1, contentHtml: '<p>Read</p>' };
const optional = { ...reading, componentId: 'O', title: 'Optional podcast', type: 'podcast', expectedOtjh: 0 };
const quiz = { ...reading, componentId: 'Q', title: 'Related quiz', type: 'quiz', expectedOtjh: 0, isQuiz: true,
  quizMeta: { quizId: 7, questions: 1, duration: null, timeUnit: null } };
const second = { ...reading, componentId: 'R2', weekId: 'W2', title: 'Second required reading' };
const props: ActivitySidebarProps = { kind: 'commercial', id: '11', moduleTitle: 'Sample module', weekTitle: 'Week 1',
  currentComponentId: 'R', weekComponents: [reading, optional, quiz], completedIds: new Set(['R']),
  weeks: [{ key: 'W1', weekId: 'W1', week: 'Week 1', count: 3, completed: 1, active: true, components: [reading, optional, quiz] },
    { key: 'W2', weekId: 'W2', week: 'Week 2', count: 2, completed: 0, active: false,
      components: [second, { ...optional, componentId: 'O2', weekId: 'W2' }] }], routeFor: component => `/activity/${component.componentId}` };
function loaded(enabled = true) {
  vi.mocked(useMyLearningModule).mockReturnValue({ isFetching: false, loading: false, error: '', refresh: vi.fn(),
    data: { showRequiredActivitiesOnly: enabled, detail: { components: [reading, quiz, second] } } as unknown as MyLearningModule });
}

it.each(['commercial', 'apprenticeship'])('keeps admin policy through activity, quiz and week navigation (%s)', kind => {
  loaded();
  const view = render(<MemoryRouter><PresentedActivitySidebar {...props} kind={kind} /></MemoryRouter>);
  expect(useMyLearningModule).toHaveBeenCalledWith(kind, '11', 'current:M', false, true, true);
  expect(screen.queryByRole('group', { name: 'Activity filter' })).toBeNull();
  expect(screen.queryByText('Optional podcast')).toBeNull();
  expect(screen.getByText('Related quiz')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /Week 2.*1 components/ }));
  expect(screen.getByText('Second required reading')).toBeVisible();
  expect(screen.queryByText('Optional podcast')).toBeNull();
  view.rerender(<MemoryRouter><PresentedActivitySidebar {...props} kind={kind} currentComponentId={undefined} currentQuizId={7} /></MemoryRouter>);
  expect(screen.queryByRole('button', { name: 'All activities' })).toBeNull();
  expect(screen.queryByText('Optional podcast')).toBeNull();
});

it('restores the original list and controls when disabled', () => {
  loaded(false);
  render(<MemoryRouter><PresentedActivitySidebar {...props} /></MemoryRouter>);
  expect(screen.getByRole('button', { name: 'All activities' })).toBeVisible();
  expect(screen.getByText('Optional podcast')).toBeVisible();
});

it('never shows the unfiltered list while policy is loading or failed', () => {
  const refresh = vi.fn();
  vi.mocked(useMyLearningModule).mockReturnValue({ isFetching: false, data: null, loading: true, error: '', refresh });
  const view = render(<MemoryRouter><PresentedActivitySidebar {...props} /></MemoryRouter>);
  expect(screen.queryByText('Optional podcast')).toBeNull();
  expect(screen.queryByRole('button', { name: 'All activities' })).toBeNull();
  vi.mocked(useMyLearningModule).mockReturnValue({ isFetching: false, data: null, loading: false, error: 'Unavailable', refresh });
  view.rerender(<MemoryRouter><PresentedActivitySidebar {...props} id="12" /></MemoryRouter>);
  expect(screen.getByText('Could not load module activities')).toBeVisible();
  expect(screen.queryByText('Optional podcast')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /try again/i }));
  expect(refresh).toHaveBeenCalledOnce();
});
