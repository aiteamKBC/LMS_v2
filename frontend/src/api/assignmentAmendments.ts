import { learningFetch } from '@/lib/personalLearning';
import { invalidateLearnerReads } from './learnerRead';
import type { StoredLearningReflectionSubmission } from './reflectionSubmission';

export type AssignmentAmendmentResult = Pick<StoredLearningReflectionSubmission,
  'assignmentAnswer' | 'monthlyAssignment' | 'submissionAttempts' | 'assignmentEdit'>;

export class AssignmentAmendmentError extends Error {
  status: number;
  constructor(message: string, status: number) { super(message); this.status = status; }
}

export async function amendAssignmentSubmission(input: {
  learnerKind: 'commercial' | 'apprenticeship'; learnerId: string; activityId: string;
  submissionId: string; revision: number; assignmentAnswer: string; addedFileIds: string[];
}): Promise<AssignmentAmendmentResult> {
  const response = await learningFetch('/learner_api/reflection/submissions/', {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input),
  });
  const result = await response.json();
  if (!response.ok) throw new AssignmentAmendmentError(result.error || 'Could not save your changes. Please try again.', response.status);
  invalidateLearnerReads();
  return result;
}
