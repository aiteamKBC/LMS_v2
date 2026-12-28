import type { ReviewParticipantRole } from '@/api/reviewInstances';

export const reviewRoleLabels: Record<ReviewParticipantRole, string> = {
  advisor: 'Coach', participant: 'Learner', employer: 'Employer', referrer: 'Referrer',
};

/** Presentation only: never use these labels as booking identities or template names. */
export type ReviewDisplaySource = {
  name?: string | null;
  title?: string | null;
  type?: string | null;
  source?: string | null;
  programme?: string | null;
  reviewTypeCode?: string | null;
  reviewFamily?: string | null;
  importedReviewType?: string | null;
  importedReview?: { name?: string; type?: string } | null;
  historicalReview?: { name?: string; type?: string } | null;
  template?: { name?: string; reviewTypeCode?: string; reviewFamily?: string | null; topic?: string | null };
  occurrenceNumber?: number | null;
  sequence?: number | null;
  instance?: { occurrenceNumber?: number | null } | null;
};

const key = (value?: string | null) => (value || '').toLowerCase().replace(/[^a-z0-9]/g, '');
const labels: Record<string, string> = {
  mcm: 'Monthly Coaching Meeting', aptemmcm: 'Monthly Coaching Meeting',
  monthlycoaching: 'Monthly Coaching Meeting', monthlycoachingmeeting: 'Monthly Coaching Meeting',
  pr: 'Progress Review', progressreview: 'Progress Review', aptemprogressreview: 'Progress Review',
  prskillsradar: 'Progress Review + Skills Radar', progressreviewskillsradar: 'Progress Review + Skills Radar',
};

export function reviewDisplayLabel(review?: ReviewDisplaySource | null): string | undefined {
  if (!review) return undefined;
  const classification = review.template?.reviewFamily || review.reviewFamily
    || review.importedReview?.type || review.importedReviewType || review.historicalReview?.type
    || review.template?.reviewTypeCode || review.reviewTypeCode;
  if (classification) return labels[key(classification)];
  return labels[key(review.type)] || (review.source === 'mcr' ? labels.mcm : labels[key(review.source)]);
}

export function reviewDisplayTitle(review?: ReviewDisplaySource | null, fallback = 'Review', includeOccurrence = true): string {
  const publicLabel = reviewDisplayLabel(review);
  const label = publicLabel || review?.template?.name || review?.importedReview?.name
    || review?.name || review?.title || fallback;
  const number = review?.instance?.occurrenceNumber ?? review?.occurrenceNumber ?? (publicLabel ? review?.sequence : undefined);
  return includeOccurrence && typeof number === 'number' && Number.isInteger(number) && number > 0 && !/\s#\d+$/.test(label)
    ? `${label} #${number}` : label;
}

export function reviewDisplayTopic(review?: ReviewDisplaySource | null): string | null {
  if (!reviewDisplayLabel(review)) return null;
  const topic = (review?.template?.topic ?? review?.importedReview?.name ?? review?.historicalReview?.name
    ?? review?.title ?? review?.name ?? review?.template?.name ?? '').trim();
  if (!topic || /^(?:phase\s+[a-z](?:[.\s]\d+)*(?:\s|$)|global\s+(?:mcm|pr)\b|(?:mcm|pr)\s+(?:custom\s+template|programme\s+override)\b|c\d+\s+test\b|review\s+test$)/i.test(topic)) return null;
  const simple = key(topic).replace(/\d+(?:new)?$/, '');
  if (labels[simple] || simple === 'mcr' || simple === 'progressreviewskillzradar') return null;
  const programme = key(review?.programme);
  if (programme && [programme, `${programme}mcm`, `${programme}pr`].includes(key(topic))) return null;
  return topic;
}
