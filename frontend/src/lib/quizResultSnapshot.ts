import type { LearnerQuizQuestionResult } from '@/api/learnerDetail';
import type { QuizQuestion } from '@/api/quizzes';

/** Resolve presentation only: saved fields win; never recompute a result. */
export function resolveQuizResultSnapshot(stored: LearnerQuizQuestionResult, current?: QuizQuestion) {
  const type = (stored.type ?? current?.type ?? 'single_choice') as QuizQuestion['type'];
  const options = stored.answerOptions ?? current?.answers ?? [];
  const labels = (ids: number | number[] | null | undefined) => {
    if (ids == null) return null;
    const values = Array.isArray(ids) ? ids : [ids];
    if (!values.length) return null;
    const text = values.map(id => options.find(answer => String(answer.id) === String(id)))
      .map(answer => answer?.text ?? answer?.left ?? answer?.label);
    return text.every(value => value != null)
      ? text.join(type === 'ordering' ? ' -> ' : ', ')
      : 'Answer text unavailable for this historical attempt';
  };
  let correct = labels(stored.correctAnswerId);
  // Compatibility for old structural answers that did not retain answer IDs.
  // Redacted attempts have neither keys nor options from which to infer a key.
  if (!correct && current && !('correctText' in stored)) {
    const text = options.map(answer => answer.text).filter((value): value is string => Boolean(value));
    if (type === 'fill_gap' || type === 'keywords') correct = text.join(' / ') || null;
    if (type === 'matching' || type === 'image_matching') correct = text.join('; ') || null;
  }
  return {
    questionId: stored.questionId,
    questionText: stored.questionText ?? current?.text ?? 'Question no longer available',
    imageUrl: stored.imageUrl ?? current?.imageUrl,
    type,
    points: stored.possible ?? current?.points ?? 0,
    possible: stored.possible ?? current?.points ?? 0,
    earned: Number(stored.earned || 0),
    correct: Boolean(stored.correct),
    chosenAnswer: 'chosenText' in stored ? stored.chosenText ?? null : labels(stored.chosenAnswerId),
    correctAnswer: 'correctText' in stored ? stored.correctText ?? null : correct,
  };
}
