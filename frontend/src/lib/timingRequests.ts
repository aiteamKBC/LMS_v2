/** One timing mutation per learner, including across tabs when Web Locks exist. */
const pending = new Map<string, Promise<unknown>>();

export function serializeTimingRequest<T>(kind: string | undefined, learnerId: string | undefined,
  send: () => Promise<T>): Promise<T> {
  // Commercial/apprenticeship share the server's Created_users identity space.
  const owner = `${kind === 'personal' ? 'personal' : 'learner'}:${learnerId || ''}`;
  const previous = pending.get(owner);
  const request = (async () => {
    if (previous) await previous.catch(() => undefined);
    if (typeof navigator !== 'undefined' && navigator.locks) {
      return navigator.locks.request(`lms-timing:${owner}`, send);
    }
    // Unsupported browsers still serialize this document. Server ownership
    // locks remain authoritative between other tabs/devices/processes.
    return send();
  })();
  pending.set(owner, request);
  void request.finally(() => { if (pending.get(owner) === request) pending.delete(owner); }).catch(() => undefined);
  return request;
}
