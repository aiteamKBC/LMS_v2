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
  expect(url.searchParams.get('offset')).toBe('0');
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
