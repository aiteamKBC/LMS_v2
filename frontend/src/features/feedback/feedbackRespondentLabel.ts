import type { FeedbackResponse } from '@/api/feedback';

export function feedbackRespondentLabel(response: Pick<FeedbackResponse, 'formType' | 'learnerId'>): string {
  if (response.formType === 'post_progress_review_employer') return 'Employer';
  if (['attendee_feedback', 'post_event', 'event_rsvp'].includes(response.formType)) {
    // The API masks anonymous identities with null; an identified guest has ''.
    if (response.learnerId === null) return 'Attendee';
    return response.learnerId ? 'Learner' : 'Guest';
  }
  return 'Learner';
}
