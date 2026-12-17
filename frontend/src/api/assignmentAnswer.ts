import type { LearnerKind } from './learnerDetail';
import { learningFetch } from '@/lib/personalLearning';

async function readResponse(response: Response): Promise<Record<string, unknown>> {
  let data: Record<string, unknown>;
  try {
    data = await response.json();
  } catch {
    throw new Error('Could not read the answer file. Please try again.');
  }
  if (!response.ok) {
    throw new Error(typeof data?.error === 'string' ? data.error
      : response.status === 401 || response.status === 403
        ? 'Sign in again, then choose your answer file.' : 'Could not read the answer file. Please try again.');
  }
  return data;
}

/** Extract text for the answer field. This does not upload evidence to storage. */
export async function importAssignmentAnswer(kind: LearnerKind, learnerId: string, file: File, signal: AbortSignal): Promise<string> {
  const url = `/learner_api/reflection/assignment/${encodeURIComponent(kind)}/${encodeURIComponent(learnerId)}/read-answer/`;
  const csrf = await readResponse(await learningFetch(url, { credentials: 'same-origin', signal }));
  if (typeof csrf.csrfToken !== 'string' || !csrf.csrfToken) throw new Error('Could not prepare the file reader. Please try again.');
  const body = new FormData();
  body.append('file', file);
  const result = await readResponse(await learningFetch(url, {
    method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': csrf.csrfToken }, body, signal,
  }));
  if (typeof result.answerText !== 'string' || !result.answerText.trim()) throw new Error('No readable text was found in this file.');
  return result.answerText;
}
