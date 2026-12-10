import { fetchAssignedLearnerProgress, type AssignedLearnerProgress, type LearnerTarget } from '@/api/assignedLearners';

/**
 * Learner progress for one open Assigned Learners dialog.
 *
 * Each learner's progress is a full My Learning build on the server (tens of
 * seconds for a large programme), and it does not depend on the dialog's status
 * filter, search or page. So results are kept per learner for the life of the
 * dialog, and changing the filter only re-points the queue: requests already
 * running finish and are kept instead of being aborted and recomputed from the
 * first learner. Individual results can finish independently; a bounded pool
 * avoids both blocking fast learners behind a slow one and flooding the server.
 */
const MAX_CONCURRENT = 3;

export type ProgressLoader = ReturnType<typeof createProgressLoader>;

export function createProgressLoader(target: LearnerTarget) {
  const results = new Map<string, AssignedLearnerProgress>();
  const listeners = new Set<() => void>();
  let wanted: string[] = [];
  let controller: AbortController | null = null;
  const pending = new Set<string>();
  let paused = false;
  let version = 0;
  const emit = () => { version += 1; listeners.forEach(listener => listener()); };

  const pump = () => {
    if (paused || !controller) return;
    const own = controller;
    while (pending.size < MAX_CONCURRENT) {
      const id = wanted.find(id => !results.has(id) && !pending.has(id));
      if (!id) break;
      pending.add(id);
      void (async () => {
        try {
          const rows = await fetchAssignedLearnerProgress(target, [id], own.signal);
          if (own.signal.aborted) return;
          results.set(id, rows[id]);
        } catch (reason) {
          if (own.signal.aborted) return;
          const message = reason instanceof Error ? reason.message : 'Progress is unavailable. Please retry.';
          results.set(id, { error: message });
          // A whole request failed (backend restarting, proxy 502, timeout):
          // the next one would fail the same way in milliseconds and mark the
          // entire roster unavailable. Pause; "Retry progress" resumes.
          paused = true;
        } finally {
          pending.delete(id);
          if (!own.signal.aborted) emit();
          pump();
        }
      })();
    }
  };

  return {
    /** The learners currently on screen, in display order. */
    want(ids: string[]) { wanted = ids; void pump(); },
    get: (id: string) => results.get(id),
    version: () => version,
    hasErrors: (ids: string[]) => paused || ids.some(id => { const row = results.get(id); return Boolean(row && 'error' in row); }),
    retryErrors() {
      for (const [id, row] of results) if ('error' in row) results.delete(id);
      paused = false;
      emit(); void pump();
    },
    subscribe(listener: () => void) { listeners.add(listener); return () => { listeners.delete(listener); }; },
    start() { if (!controller) { controller = new AbortController(); void pump(); } },
    stop() { controller?.abort(); controller = null; },
  };
}
