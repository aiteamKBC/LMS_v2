import type { LearnerKind } from '@/api/learnerDetail';
import { readLearnerJson } from '@/api/learnerRead';
import { fetchMonthlySubmissionDates } from '@/api/monthlySubmission';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';

const noSnapshot = () => undefined;

// Preserve the canonical plan hook's 30s caller budget for these two reads.
// Removing its unrelated contract dependency must not extend either deadline.
async function assignmentRead<T>(read: (signal: AbortSignal) => Promise<T>, signal: AbortSignal | undefined, message: string) {
  const controller = new AbortController();
  let timedOut = false;
  const cancel = () => controller.abort();
  if (signal?.aborted) cancel();
  else signal?.addEventListener('abort', cancel, { once: true });
  const timer = window.setTimeout(() => { timedOut = true; controller.abort(); }, 30_000);
  try { return await read(controller.signal); }
  catch (error) {
    if (timedOut) throw new Error(message);
    throw error;
  } finally {
    window.clearTimeout(timer);
    signal?.removeEventListener('abort', cancel);
  }
}

const readDates = (kind: LearnerKind, id: string, signal?: AbortSignal, fresh = false) =>
  assignmentRead(requestSignal => fetchMonthlySubmissionDates(kind, id, { signal: requestSignal, revalidate: fresh }),
    signal, 'Assignment dates could not be loaded. Please try again.');

export async function readStatuses(kind: LearnerKind, id: string, signal?: AbortSignal) {
  const query = new URLSearchParams({ learnerKind: kind, learnerId: id });
  const data = await assignmentRead(requestSignal => readLearnerJson<{
    statuses: { activityType: string; activityId: string; status: string; submissionCount?: number }[];
  }>(`/learner_api/reflection/submissions/?${query}`, { signal: requestSignal, revalidate: true }),
  signal, 'Submission statuses could not be loaded. Please try again.');
  if (!Array.isArray(data.statuses)) throw new Error('Submission statuses could not be loaded.');
  const assignments = data.statuses.filter(row => row.activityType === 'assignment');
  return {
    statuses: Object.fromEntries(assignments.map(row => [row.activityId, row.status])),
    submissionCounts: Object.fromEntries(assignments.flatMap(row =>
      row.submissionCount !== undefined && Number.isInteger(row.submissionCount) && row.submissionCount >= 0
        ? [[row.activityId, row.submissionCount]] : [])),
  };
}

/** Studio needs assignment dates and saved statuses. The Training Plan contract
 * only decorates the Tab View card with programme labels; it does not resolve
 * assignment membership or the reporting month. Keep Tab View's reads intact. */
export function useStudioAssignmentPlan(kind?: LearnerKind, id?: string) {
  const dates = useLiveLearnerRead(kind, id, !!kind && !!id, readDates, noSnapshot);
  const submissions = useLiveLearnerRead(kind, id, !!kind && !!id, readStatuses, noSnapshot);
  return {
    metadata: dates.data,
    statuses: submissions.data?.statuses ?? null,
    submissionCounts: submissions.data?.submissionCounts ?? {},
    loading: dates.loading || submissions.loading,
    errors: [dates.error, submissions.error].filter(Boolean),
    retry: () => { dates.refresh(); submissions.refresh(); },
  };
}
