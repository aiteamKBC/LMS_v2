import { coachFetch } from '@/lib/coachFetch';
import type { MarkingQueueRequest, MarkingQueueResponse, MarkingScope, MarkingSubmission } from '../types/marking.types';

/** The work shown by the coach Marking page and its Dashboard card. */
export const COACH_MARKING_KIND = 'assignment' as const;

export function markingEndpoint(scope: MarkingScope) {
  return scope === 'personal' ? '/coach_api/coach/personal-marking' : '/coach_api/coach/marking-queue';
}

export async function fetchMarkingQueue<T = MarkingSubmission>(request: MarkingQueueRequest, signal?: AbortSignal): Promise<MarkingQueueResponse<T>> {
  const query = new URLSearchParams({
    status: request.status,
    ...(request.kind === 'all' ? {} : { kind: request.kind }),
    page: String(request.page),
    page_size: String(request.pageSize ?? 25),
  });
  if (request.scope === 'official' && request.learnerId) query.set('learnerId', request.learnerId);
  const response = await coachFetch(`${markingEndpoint(request.scope)}?${query}`, ...(signal ? [{ signal }] : []));
  const text = await response.text();
  const data = text ? JSON.parse(text) as MarkingQueueResponse<T> : {};
  if (!response.ok) throw new Error(data.detail || data.message || 'Unable to load the marking queue.');
  return data;
}

export async function fetchMarkingDetail<T>(scope: MarkingScope, submissionId: string): Promise<T | null> {
  const response = await coachFetch(`${markingEndpoint(scope)}/${submissionId}`);
  const text = await response.text();
  const data = text ? JSON.parse(text) as { item?: T; detail?: string } : {};
  if (!response.ok) throw new Error(data.detail || 'Unable to load this submission.');
  return data.item || null;
}

export async function fetchMarkingSidebarQueue<T>(scope: MarkingScope, selection: Pick<MarkingQueueRequest, 'kind' | 'learnerId'> = { kind: 'all' }) {
  return fetchMarkingQueue<T>({ scope, status: 'all', ...selection, page: 1, pageSize: 25 });
}

