import { expect, it } from 'vitest';
import type { LearnerDetail } from '@/api/learnerDetail';
import { nextActivityRoute } from './useComponentActivityLifecycle';

it('uses the projected list for Next activity, keeping related quizzes and skipping optional content', () => {
  const row = { module: 'Sample module', moduleId: 'M', week: 'Week 1', weekId: 'W',
    type: 'reading', expectedOtjh: 1, contentHtml: '<p>Read</p>' };
  const detail = { id: '11', modules: ['Sample module'], week: [{ module: 'Sample module', moduleId: 'M', week: 'Week 1', weekId: 'W' }],
    quizAttempts: [], videoProgress: [], componentProgress: [],
    components: [{ ...row, componentId: 'R', component: 'Core reading' },
      { ...row, componentId: 'O', component: 'Optional content', expectedOtjh: 0 },
      { ...row, componentId: 'Q', component: 'Related quiz', isQuiz: true, type: 'quiz', expectedOtjh: 0,
        quizMeta: { quizId: 7, questions: 1, duration: null, timeUnit: null } }] } as unknown as LearnerDetail;
  expect(nextActivityRoute(detail, 'R', 'commercial', '11')?.label).toContain('Optional content');
  const projected = { ...detail, components: detail.components.filter(component => component.componentId !== 'O') };
  expect(nextActivityRoute(projected, 'R', 'commercial', '11')?.href).toContain('/quiz/');
  expect(nextActivityRoute(projected, 'R', 'commercial', '11')?.label).toContain('Related quiz');
  expect(nextActivityRoute(projected, 'Q', 'commercial', '11')).toBeNull();
});
