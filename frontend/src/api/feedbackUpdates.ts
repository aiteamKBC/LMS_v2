import type { LearnerKind } from './learnerDetail';
import { peekLearnerJson, readLearnerJson } from './learnerRead';

/** Feedback a coach changed after sending it. The earlier wording is never sent to the learner. */
export interface FeedbackUpdate {
  id: string; activityType: string; activityId: string; title: string; updatedAt: string;
}
export interface FeedbackUpdates { updates: FeedbackUpdate[] }

const path = (kind: LearnerKind, id: string) => `/learner_api/feedback-updates/${kind}/${encodeURIComponent(id)}/`;
export const feedbackUpdates = {
  read: async (kind: LearnerKind, id: string, signal?: AbortSignal, fresh = false) => {
    const value = await readLearnerJson<FeedbackUpdates>(path(kind, id), { signal, revalidate: fresh, ttlMs: 30_000 });
    if (!Array.isArray(value?.updates)) throw new Error('Could not load coach feedback updates.');
    return value;
  },
  peek: (kind: LearnerKind, id: string) => peekLearnerJson<FeedbackUpdates>(path(kind, id)),
};

const names: Record<string, string> = { assignment: 'assignment', extra_activity: 'extra activity', quiz: 'quiz reflection' };
export const feedbackUpdateDetail = (update: FeedbackUpdate) => `Your coach updated the feedback on this ${names[update.activityType] ?? 'reflection'}.`;
export const feedbackUpdateTitle = (update: FeedbackUpdate) => update.title || 'Coach feedback';

/** The learner page that shows this feedback. */
export function feedbackUpdateHref({ activityType, activityId }: FeedbackUpdate, kind: string, learnerId: string) {
  const learner = `${encodeURIComponent(kind)}/${encodeURIComponent(learnerId)}`;
  const target = encodeURIComponent(activityId);
  if (activityType === 'assignment') return `/learner/monthly-submission/${learner}?assignment=${target}`;
  if (activityType === 'extra_activity') return `/learner/monthly-submission/${learner}?view=extras&assignment=${target}`;
  const quiz = activityType === 'quiz' && activityId.match(/^quiz-(\d+)$/);
  return quiz ? `/learner/quiz/${learner}/${quiz[1]}` : `/learner/component/${learner}/${target}`;
}
