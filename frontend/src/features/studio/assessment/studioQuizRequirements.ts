import type { LearnerDetail, LearnerKind } from '@/api/learnerDetail';
import { readLearnerJson } from '@/api/learnerRead';

/** In-flight deduplication and account invalidation use the canonical reader. */
export async function fetchStudioQuizRequirements(
  kind: LearnerKind, learnerId: string, componentId: string, quizId: string,
): Promise<LearnerDetail> {
  const query = new URLSearchParams({ content: 'studio-quiz', component_id: componentId, quiz_id: quizId });
  const detail = await readLearnerJson<LearnerDetail>(
    `/learner_api/learner-detail/${kind}/${encodeURIComponent(learnerId)}/?${query}`,
  );
  const component = detail.components?.[0];
  if (String(detail.id) !== learnerId || detail.components?.length !== 1
      || component?.componentId !== componentId || String(component.quizMeta?.quizId) !== quizId) {
    throw new Error('The server returned different quiz requirements. Please try again.');
  }
  return detail;
}
