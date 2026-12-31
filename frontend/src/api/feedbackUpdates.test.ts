import { expect, it } from 'vitest';
import { feedbackUpdateDetail, feedbackUpdateHref } from './feedbackUpdates';

const update = (activityType: string, activityId: string) => ({ id: 'S1', activityType, activityId, title: 'Work', updatedAt: '2026-12-31T11:20:00Z' });
it.each([
  ['assignment', 'C1', '/learner/monthly-submission/commercial/42?assignment=C1', 'assignment'],
  ['extra_activity', 'extra:9', '/learner/monthly-submission/commercial/42?view=extras&assignment=extra%3A9', 'extra activity'],
  ['quiz', 'quiz-7', '/learner/quiz/commercial/42/7', 'quiz reflection'],
  ['video', 'C2', '/learner/component/commercial/42/C2', 'reflection'],
])('sends %s feedback to the page that shows it', (type, id, href, name) => {
  expect(feedbackUpdateHref(update(type, id), 'commercial', '42')).toBe(href);
  expect(feedbackUpdateDetail(update(type, id))).toBe(`Your coach updated the feedback on this ${name}.`);
});
