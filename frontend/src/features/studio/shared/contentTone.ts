import { componentContentKind } from '@/utils/learnerJourney';

/** Presentation only; never changes an activity's type, routing or status. */
export function studioContentTone(type: string, isQuiz = false) {
  if (isQuiz) return 'assessment';
  const kind = componentContentKind(type);
  if (kind === 'reading') return 'reading';
  if (kind === 'audio') return 'audio';
  if (kind === 'reflection') return 'reflection';
  return 'learning';
}
