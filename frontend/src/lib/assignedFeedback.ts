import type { FeedbackFormType, LearnerFeedbackListItem } from '@/api/feedback';
import { FEEDBACK_TYPE_LABELS } from '@/features/feedback/feedbackDashboardData';

export const ASSIGNED_FEEDBACK_PREFIX = '/feedback/assigned';

export function assignedFeedbackType(value: string | undefined): FeedbackFormType | null {
  return value && Object.hasOwn(FEEDBACK_TYPE_LABELS, value) ? value as FeedbackFormType : null;
}

export function assignedFeedbackPath(type: FeedbackFormType): string {
  return `${ASSIGNED_FEEDBACK_PREFIX}/${type}`;
}

export function assignedFeedbackRole(type: FeedbackFormType): 'employer' | 'learner' {
  return type === 'post_progress_review_employer' ? 'employer' : 'learner';
}

export function learnerFeedbackFormPath(form: LearnerFeedbackListItem): string {
  if (form.reviewDeliveryId) return `/learner/feedback/review/${form.reviewDeliveryId}`;
  if (form.deliveryId) return `/learner/feedback/delivery/${form.deliveryId}`;
  return `/learner/feedback/${form.id}`;
}

export function latestLearnerFeedbackPath(forms: LearnerFeedbackListItem[], type: FeedbackFormType): string | null {
  const assignedAt = (form: LearnerFeedbackListItem) => Date.parse(form.eventAssignment?.assignedAt ?? form.assignedAt ?? '') || 0;
  const latest = forms.filter(form => form.formType === type
      && (type !== 'post_event' || form.eventAssignment?.confirmed))
    .sort((left, right) => assignedAt(right) - assignedAt(left))[0];
  if (!latest) return null;
  const query = latest.eventRecipientId ? `?eventRecipientId=${latest.eventRecipientId}` : '';
  return `${learnerFeedbackFormPath(latest)}${query}`;
}
