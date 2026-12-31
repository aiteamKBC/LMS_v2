import { invalidateLearnerReads } from './learnerRead';

export type LearnerPresentationSettings = {
  learnerId: string;
  showRequiredActivitiesOnly: boolean;
  csrfToken: string;
};

export async function learnerPresentationSettings(id: string, change?: { enabled: boolean; csrfToken: string }, signal?: AbortSignal) {
  const response = await fetch(`/learner_api/enrolment-users/${encodeURIComponent(id)}/presentation-settings/`, {
    credentials: 'include', cache: 'no-store', signal,
    ...(change ? { method: 'PUT', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': change.csrfToken },
      body: JSON.stringify({ showRequiredActivitiesOnly: change.enabled }) } : {}),
  });
  const result = await response.json() as LearnerPresentationSettings & { error?: string };
  if (!response.ok) throw new Error(result.error || 'Could not load or save learning settings.');
  if (result.learnerId !== id || typeof result.showRequiredActivitiesOnly !== 'boolean' || !result.csrfToken) {
    throw new Error('Learning settings response was incomplete. Please try again.');
  }
  if (change) invalidateLearnerReads();
  return result;
}
