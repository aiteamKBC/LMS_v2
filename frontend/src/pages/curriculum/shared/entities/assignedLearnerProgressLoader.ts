import { fetchAssignedLearnerProgress, type AssignedLearnerProgress, type LearnerTarget } from '@/api/assignedLearners';

/**
 * Learner progress for one open Assigned Learners dialog.
 *
 * Each learner's progress is a full My Learning build on the server (tens of
 * seconds for a large programme), and it does not depend on the dialog's status
 * filter, search or page. So results are kept per learner for the life of the
 * dialog, and changing the filter only re-points the queue: the batch already
 * running finishes and is kept instead of being aborted and recomputed from the
 * first learner. Batches stay small and strictly one at a time, so the first rows
 * fill in sooner and the dialog never holds more than one browser connection.
 */
const BATCH_SIZE = 2;

export type ProgressLoader = ReturnType<typeof createProgressLoader>;

export function createProgressLoader(target: LearnerTarget) {
  const results = new Map<string, AssignedLearnerProgress>();
  const listeners = new Set<() => void>();
  let wanted: string[] = [];
  let controller: AbortController | null = null;
  let running = false;
  let version = 0;
  const emit = () => { version += 1; listeners.forEach(listener => listener()); };

  const pump = async () => {
    if (running || !controller) return;
    running = true;
    const own = controller;
    try {
      while (!own.signal.aborted) {
        const batch = wanted.filter(id => !results.has(id)).slice(0, BATCH_SIZE);
        if (!batch.length) break;
        try {
          const rows = await fetchAssignedLearnerProgress(target, batch, own.signal);
          if (own.signal.aborted) break;
          batch.forEach(id => results.set(id, rows[id]));
        } catch (reason) {
          if (own.signal.aborted) break;
          const message = reason instanceof Error ? reason.message : 'Progress is unavailable. Please retry.';
          batch.forEach(id => results.set(id, { error: message }));
          // A whole request failed (backend restarting, proxy 502, timeout):
          // the next one would fail the same way in milliseconds and mark the
          // entire roster unavailable. Pause; "Retry progress" resumes.
          emit();
          break;
        }
        emit();
      }
    } finally {
      running = false;
      // Stopped and restarted while a batch was in flight (React remounts):
      // carry on with the new controller.
      if (controller && controller !== own) void pump();
    }
  };

  return {
    /** The learners currently on screen, in display order. */
    want(ids: string[]) { wanted = ids; void pump(); },
    get: (id: string) => results.get(id),
    version: () => version,
    hasErrors: (ids: string[]) => ids.some(id => { const row = results.get(id); return Boolean(row && 'error' in row); }),
    retryErrors() {
      for (const [id, row] of results) if ('error' in row) results.delete(id);
      emit(); void pump();
    },
    subscribe(listener: () => void) { listeners.add(listener); return () => { listeners.delete(listener); }; },
    start() { if (!controller) { controller = new AbortController(); void pump(); } },
    stop() { controller?.abort(); controller = null; },
  };
}
