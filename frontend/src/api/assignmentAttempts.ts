export interface SubmissionAttempt {
  number: number;
  status: string;
  submittedAt: string | null;
  reviewedAt: string | null;
  reviewedBy: string;
  coachFeedback: string;
  /** Set when the coach changed the feedback after first sending it. */
  feedbackUpdatedAt?: string | null;
  answer: string;
  actualTimeHours?: string | number | null;
}
