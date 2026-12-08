import type { MarkingQueueKind } from './types/marking.types';

/** Carry the queue selection through detail/sidebar/back navigation. */
export function markingSelection(params: URLSearchParams, personal: boolean) {
  const requestedKind = params.get('kind');
  const kind: MarkingQueueKind = requestedKind === 'assignment' || requestedKind === 'reflection'
    ? requestedKind : personal ? 'assignment' : 'all';
  const learnerId = personal ? undefined : params.get('learnerId') || undefined;
  const query = new URLSearchParams();
  if (personal) query.set('scope', 'personal');
  if (learnerId) query.set('learnerId', learnerId);
  if (params.has('kind')) query.set('kind', kind);
  for (const key of ['status', 'page']) {
    const value = params.get(key);
    if (value) query.set(key, value);
  }
  return { kind, learnerId, query: query.size ? `?${query}` : '' };
}
