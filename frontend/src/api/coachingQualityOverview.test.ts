import { afterEach, beforeEach, expect, it, vi } from 'vitest';

beforeEach(() => vi.resetModules());
afterEach(() => vi.unstubAllGlobals());

it('shares the overview review request and asks for the compact page', async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ reviews: [], coaches: [], nextOffset: null }) });
  vi.stubGlobal('fetch', fetch);
  const { overviewQualityReviews } = await import('./coachingQualityReviews');
  const filters = { start: '2026-11-01', end: '2026-11-30', coachEmail: '', status: '', timeZone: 'Africa/Cairo', search: '' };
  await Promise.all([overviewQualityReviews(filters), overviewQualityReviews(filters)]);
  expect(fetch).toHaveBeenCalledTimes(1);
  const url = new URL(fetch.mock.calls[0][0], 'http://localhost');
  expect(url.pathname).toBe('/coach_api/coaching-recordings/quality/reviews');
  expect(url.searchParams.get('overview')).toBe('1');
  expect(url.searchParams.get('pageSize')).toBe('1000');
  expect(url.searchParams.get('offset')).toBe('0');
});

it('preserves normal review pagination outside the executive overview', async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ reviews: [], coaches: [], nextOffset: null }) });
  vi.stubGlobal('fetch', fetch);
  const { qualityReviews } = await import('./coachingQualityReviews');
  await qualityReviews({ start: '2026-11-01', end: '2026-11-30', coachEmail: '', status: '', timeZone: 'Africa/Cairo', search: '' }, 30);
  const url = new URL(fetch.mock.calls[0][0], 'http://localhost');
  expect(url.searchParams.get('offset')).toBe('30');
  expect(url.searchParams.has('overview')).toBe(false);
  expect(url.searchParams.has('pageSize')).toBe(false);
});

it('loads published form definitions for the overview in one request', async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ forms: [], templates: {} }) });
  vi.stubGlobal('fetch', fetch);
  const { overviewQualityForms } = await import('./coachingQualityReviews');
  await overviewQualityForms();
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch.mock.calls[0][0]).toBe('/coach_api/coaching-recordings/quality/forms?includeDefinitions=1');
});

it('invalidates the overview snapshot after a Quality save', async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ forms: [], templates: {} }) });
  vi.stubGlobal('fetch', fetch);
  const { overviewQualityForms, invalidateQualityReviews } = await import('./coachingQualityReviews');
  await overviewQualityForms();
  invalidateQualityReviews();
  await overviewQualityForms();
  expect(fetch).toHaveBeenCalledTimes(2);
});

it('loads ticket states in batches of 100 so each query string stays small', async () => {
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ tickets: {} }) });
  vi.stubGlobal('fetch', fetch);
  const { qualityReviewTickets } = await import('./coachingQualityReviews');
  const ids = Array.from({ length: 250 }, (_, index) => `00000000-0000-4000-8000-${String(index).padStart(12, '0')}`);
  await qualityReviewTickets(ids);
  expect(fetch).toHaveBeenCalledTimes(3);
  for (const [url] of fetch.mock.calls) expect(String(url).length).toBeLessThan(5000);
});

it('starts ticket batches together without waiting for the previous network response', async () => {
  let release!: (value: unknown) => void;
  const response = new Promise(resolve => { release = resolve; });
  const fetch = vi.fn().mockReturnValue(response);
  vi.stubGlobal('fetch', fetch);
  const { qualityReviewTickets } = await import('./coachingQualityReviews');
  const ids = Array.from({ length: 250 }, (_, index) => `00000000-0000-4000-8000-${String(index).padStart(12, '0')}`);
  const pending = qualityReviewTickets(ids);
  await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(3));
  release({ ok: true, json: async () => ({ tickets: {} }) });
  await expect(pending).resolves.toEqual({});
});

it('loads every Quality Review ticket page, including tickets from reviews now in draft', async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({ tickets: [{ reviewId: 'first', ticket: { reviewStatus: 'draft' } }], nextOffset: 500 }) })
    .mockResolvedValueOnce({ ok: true, json: async () => ({ tickets: [{ reviewId: 'second', ticket: { status: 'Open' } }], nextOffset: null }) });
  vi.stubGlobal('fetch', fetch);
  const { allQualityReviewTickets } = await import('./coachingQualityReviews');
  const tickets = await allQualityReviewTickets();
  expect(tickets.map((ticket) => ticket.reviewId)).toEqual(['first', 'second']);
  expect(tickets[0].ticket.reviewStatus).toBe('draft');
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(new URL(fetch.mock.calls[1][0], 'http://localhost').searchParams.get('offset')).toBe('500');
});

it('classifies tickets once for every Quality view', async () => {
  const { qualityTicketBucket } = await import('./coachingQualityReviews');
  const base = { id: 't', publicId: 'KBC-1', assignedTo: '', assignedAccountId: null, notesCount: 0, lastUpdate: null, version: 'v', syncPending: false };
  expect(qualityTicketBucket(undefined)).toBe('none');
  expect(qualityTicketBucket({ ...base, status: 'Open' })).toBe('open');
  expect(qualityTicketBucket({ ...base, status: 'Resolved' })).toBe('closed');
  expect(qualityTicketBucket({ ...base, status: 'Closed' })).toBe('closed');
  expect(qualityTicketBucket({ ...base, status: 'Pending synchronization', automationPending: true })).toBe('pending');
  expect(qualityTicketBucket({ ...base, status: 'unavailable' })).toBe('unavailable');
});
