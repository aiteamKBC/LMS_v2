import { COACH_MARKING_KIND, fetchMarkingQueue } from '@/features/coach/marking/api/markingApi';
import type { MarkingSubmission } from '@/features/coach/marking/types/marking.types';

const PAGE_SIZE = 100;

/** Read the same pending assignment queue that the coach Marking page displays. */
export async function fetchPendingMarking(signal?: AbortSignal): Promise<{ count: number; items: MarkingSubmission[] }> {
  const request = { scope: 'official', status: 'pending', kind: COACH_MARKING_KIND, pageSize: PAGE_SIZE } as const;
  const first = await fetchMarkingQueue({ ...request, page: 1 }, signal);
  const count = first.summary?.pendingItems;
  const pages = first.pagination?.totalPages;
  if (typeof count !== 'number' || !Number.isInteger(count) || count < 0
    || typeof pages !== 'number' || !Number.isInteger(pages) || pages < 0) {
    throw new Error('The pending marking count is unavailable. Please retry.');
  }

  const remaining = await Promise.all(Array.from({ length: Math.max(pages - 1, 0) }, (_, index) =>
    fetchMarkingQueue({ ...request, page: index + 2 }, signal)));
  const items = [first, ...remaining].flatMap(response => response.items ?? []);
  // The popup and card must describe one complete queue, including when work
  // changes while its pages are loading. A later retry obtains a new snapshot.
  if (new Set(items.map(item => item.id)).size !== count) {
    throw new Error('The marking queue changed while loading. Please retry.');
  }
  return { count, items };
}
