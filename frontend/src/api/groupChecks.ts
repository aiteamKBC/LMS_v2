// ============================================================================
// Group checks — learners whose saved group matched no single curriculum group.
//
// Backed by /learner_api/group-checks/ (backend/learner_api/group_checks.py).
// Such a learner stays in their previous group and is told nothing; staff see
// the check when they save the move, and in the enrolment list until it is fixed.
// ============================================================================

export type GroupCheckReason = 'unknown' | 'duplicate' | 'not-linked' | 'no-group';

export interface GroupCheck {
  /** Enrolment id. */
  learnerId: number;
  learnerName: string;
  learnerEmail: string;
  source: 'apprenticeship' | 'commercial';
  programme: string;
  cohort: string;
  /** The group staff chose. */
  group: string;
  /** The group the learner is still in; blank when they are in none. */
  currentGroup: string;
  reason: GroupCheckReason;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/learner_api/group-checks/${path}`, {
      credentials: 'include',
      ...init,
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
    });
  } catch (reason) {
    if (init?.signal?.aborted) throw reason;
    throw new Error('Could not reach the server. Please try again.');
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new Error(data?.error || `Could not load group checks (${response.status}).`);
  return data;
}

export const fetchGroupChecks = (signal?: AbortSignal) =>
  request<{ count: number; results: GroupCheck[] }>('', { signal });

/** Match the saved group again. Resolves to what is still wrong, or null once fixed. */
export const retryGroupCheck = async (learnerId: number) =>
  (await request<{ check: GroupCheck | null }>(`${learnerId}/retry/`, { method: 'POST' })).check;

/** What is wrong and what to do about it, in one or two sentences. */
export function groupCheckMessage(check: GroupCheck): string {
  if (check.reason === 'unknown') return `“${check.group}” was not found in this programme and cohort. Choose another group, or create it in Curriculum.`;
  if (check.reason === 'duplicate') return `More than one group is called “${check.group}” here. Rename one in Curriculum, then try again.`;
  if (check.reason === 'not-linked') return `“${check.group}” exists, but the learner has not been moved into it. Try again from Group checks.`;
  return 'No group is chosen for this learner. Choose one on their record.';
}

/** The learner's present position, which the save did not change. */
export function groupCheckPosition(check: GroupCheck): string {
  return check.currentGroup ? `Still in “${check.currentGroup}”.` : 'Not in any group.';
}
