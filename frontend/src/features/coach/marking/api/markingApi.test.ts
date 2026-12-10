import { beforeEach, describe, expect, it, vi } from 'vitest';

const coachFetch = vi.hoisted(() => vi.fn());
vi.mock('@/lib/coachFetch', () => ({ coachFetch }));
import { fetchMarkingDetail, fetchMarkingQueue, fetchMarkingSidebarQueue, markingEndpoint } from './markingApi';

describe('Marking API contract', () => {
  beforeEach(() => vi.clearAllMocks());

  it('keeps official and personal queue ownership separate', () => {
    expect(markingEndpoint('official')).toBe('/coach_api/coach/marking-queue');
    expect(markingEndpoint('personal')).toBe('/coach_api/coach/personal-marking');
  });

  it('passes status, kind and bounded page request fields exactly once', async () => {
    coachFetch.mockResolvedValue(new Response(JSON.stringify({ items: [], summary: {}, pagination: {} }), { status: 200 }));
    await fetchMarkingQueue({ scope: 'official', status: 'pending', kind: 'assignment', page: 2 });
    expect(coachFetch).toHaveBeenCalledExactlyOnceWith('/coach_api/coach/marking-queue?status=pending&kind=assignment&page=2&page_size=25', { signal: undefined });
  });

  it('loads detail before the distinct sidebar queue without duplicating detail', async () => {
    coachFetch
      .mockResolvedValueOnce(new Response(JSON.stringify({ item: { id: 'submission-1' } }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ items: [], summary: {} }), { status: 200 }));
    await fetchMarkingDetail('official', 'submission-1');
    await fetchMarkingSidebarQueue('official');
    expect(coachFetch.mock.calls.map(call => call[0])).toEqual([
      '/coach_api/coach/marking-queue/submission-1',
      // Both kinds are requested unless the coach selected a type filter.
      '/coach_api/coach/marking-queue?status=all&page=1&page_size=25',
    ]);
  });

  it('scopes both the list and review sidebar to a canonical learner profile', async () => {
    coachFetch.mockImplementation(() => Promise.resolve(new Response(JSON.stringify({ items: [] }))));
    await fetchMarkingQueue({ scope: 'official', status: 'pending', kind: 'all', learnerId: '42', page: 1 });
    await fetchMarkingSidebarQueue('official', { kind: 'reflection', learnerId: '42' });
    expect(coachFetch.mock.calls.map(call => call[0])).toEqual([
      '/coach_api/coach/marking-queue?status=pending&page=1&page_size=25&learnerId=42',
      '/coach_api/coach/marking-queue?status=all&kind=reflection&page=1&page_size=25&learnerId=42',
    ]);
  });

  it('never applies official learner identity to personal coursework', async () => {
    coachFetch.mockResolvedValue(new Response(JSON.stringify({ items: [] })));
    await fetchMarkingQueue({ scope: 'personal', status: 'pending', kind: 'assignment', learnerId: '42', page: 1 });
    expect(coachFetch.mock.calls[0][0]).not.toContain('learnerId');
  });

  it('reports the server public error message without treating failure as empty data', async () => {
    coachFetch.mockResolvedValue(new Response(JSON.stringify({ error: 'marking_queue_unavailable', message: 'Could not load the marking queue.' }), { status: 502 }));
    await expect(fetchMarkingQueue({ scope: 'official', status: 'pending', kind: 'all', page: 1 })).rejects.toThrow('Could not load the marking queue.');
  });
});

