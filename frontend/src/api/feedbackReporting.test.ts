import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAllCachedResources } from './cachedRequest';
import { feedbackApi } from './feedback';

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}
const response = (value: unknown, ok = true) => ({ ok, status: ok ? 200 : 503, json: async () => value });

beforeEach(() => clearAllCachedResources());
afterEach(() => vi.unstubAllGlobals());

it('shares concurrent forms, historical definitions and response reads without caching refreshes', async () => {
  const pending = deferred<ReturnType<typeof response>>();
  const fetch = vi.fn().mockReturnValue(pending.promise);
  vi.stubGlobal('fetch', fetch);
  const filters = { status: 'completed', submittedFrom: '2026-01-01', submittedTo: '2026-12-02' };
  const reads = [feedbackApi.listForms(), feedbackApi.listForms(), feedbackApi.getForm(47), feedbackApi.getForm(47),
    feedbackApi.responses(filters), feedbackApi.responses(filters)];
  expect(fetch).toHaveBeenCalledTimes(3);
  pending.resolve(response({ forms: [], responses: [], form: { id: 47 } }));
  await Promise.all(reads);
  await feedbackApi.listForms();
  expect(fetch).toHaveBeenCalledTimes(4);
});

it('shares only simultaneous feedback reads for the same learner and session', async () => {
  const pending = deferred<ReturnType<typeof response>>();
  const fetch = vi.fn().mockReturnValue(pending.promise);
  vi.stubGlobal('fetch', fetch);
  const reads = [feedbackApi.myForms(), feedbackApi.myForms(), feedbackApi.myForms('15'),
    feedbackApi.myForms('15'), feedbackApi.myForms('16')];
  expect(fetch).toHaveBeenCalledTimes(3);
  clearAllCachedResources();
  reads.push(feedbackApi.myForms());
  expect(fetch).toHaveBeenCalledTimes(4);
  pending.resolve(response({ forms: [] }));
  await Promise.all(reads);
  await feedbackApi.myForms();
  expect(fetch).toHaveBeenCalledTimes(5);
});

it('only previews a recent feedback list for its learner and still fetches the latest data', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(response({ forms: [{ id: 1 }] }))
    .mockResolvedValueOnce(response({ forms: [{ id: 2 }] }))
    .mockResolvedValueOnce(response({ forms: [] }))
    .mockResolvedValueOnce({ ...response({ error: 'Forbidden' }, false), status: 403 });
  vi.stubGlobal('fetch', fetch);
  vi.useFakeTimers();
  try {
    await feedbackApi.myForms('15');
    expect(feedbackApi.peekMyForms(15)).toEqual([{ id: 1 }]);
    expect(feedbackApi.peekMyForms('16')).toBeUndefined();
    expect(feedbackApi.peekMyForms()).toBeUndefined();
    expect(await feedbackApi.myForms('15')).toEqual({ forms: [{ id: 2 }] });
    expect(feedbackApi.peekMyForms('15')).toEqual([{ id: 2 }]);
    vi.advanceTimersByTime(30_001);
    expect(feedbackApi.peekMyForms('15')).toBeUndefined();
    await feedbackApi.myForms();
    expect(feedbackApi.peekMyForms()).toEqual([]);
    await expect(feedbackApi.myForms()).rejects.toMatchObject({ status: 403 });
    expect(feedbackApi.peekMyForms()).toBeUndefined();
  } finally {
    vi.useRealTimers();
  }
});

it('drops the Home feedback snapshot after a write or account switch', async () => {
  vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) => url.endsWith('/csrf/')
    ? response({ csrfToken: 'synthetic' }) : response({ forms: [{ id: 1 }] })));
  await feedbackApi.myForms();
  await feedbackApi.updateForm(1, { title: 'Updated' });
  expect(feedbackApi.peekMyForms()).toBeUndefined();
  await feedbackApi.myForms('15');
  clearAllCachedResources();
  expect(feedbackApi.peekMyForms('15')).toBeUndefined();
});

it('requests compact classifications and isolates different reporting scopes', async () => {
  const pending = deferred<ReturnType<typeof response>>();
  const fetch = vi.fn().mockReturnValue(pending.promise);
  vi.stubGlobal('fetch', fetch);
  const filters = { classification: 'negative' as const, submittedFrom: '2026-11-01', groupId: 'g1' };
  const reads = [feedbackApi.scoreClassifications(filters), feedbackApi.scoreClassifications(filters),
    feedbackApi.scoreClassifications({ ...filters, groupId: 'g2' })];
  expect(fetch).toHaveBeenCalledTimes(2);
  const url = new URL(fetch.mock.calls[0][0], 'http://localhost');
  expect(url.searchParams.get('classificationsOnly')).toBe('1');
  expect(url.searchParams.get('classification')).toBe('negative');
  expect(url.searchParams.get('submittedFrom')).toBe('2026-11-01');
  expect(url.searchParams.get('groupId')).toBe('g1');
  pending.resolve(response({ analytics: { insights: { classification: { total: 0, responses: [] } } } }));
  expect((await Promise.all(reads))[0]).toEqual({ total: 0, responses: [] });
});

it('aborting a remounted caller leaves the shared request available to the next caller', async () => {
  const pending = deferred<ReturnType<typeof response>>();
  const fetch = vi.fn().mockReturnValue(pending.promise);
  vi.stubGlobal('fetch', fetch);
  const first = new AbortController();
  const abandoned = feedbackApi.scoreClassifications({}, first.signal);
  const rejected = expect(abandoned).rejects.toMatchObject({ name: 'AbortError' });
  first.abort();
  const replacement = feedbackApi.scoreClassifications({});
  await rejected;
  pending.resolve(response({ analytics: { insights: { classification: { total: 7, responses: [] } } } }));
  expect((await replacement).total).toBe(7);
  expect(fetch).toHaveBeenCalledTimes(1);
});

it('retries failed reads instead of reusing a failed promise', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(response({ error: 'Temporarily unavailable' }, false))
    .mockResolvedValue(response({ forms: [] }));
  vi.stubGlobal('fetch', fetch);
  await expect(feedbackApi.listForms()).rejects.toThrow('Temporarily unavailable');
  expect(await feedbackApi.listForms()).toEqual({ forms: [] });
  expect(fetch).toHaveBeenCalledTimes(2);
});

it('does not join requests from a previous account after auth cache cleanup', async () => {
  const old = deferred<ReturnType<typeof response>>();
  const current = deferred<ReturnType<typeof response>>();
  const fetch = vi.fn().mockReturnValueOnce(old.promise).mockReturnValue(current.promise);
  vi.stubGlobal('fetch', fetch);
  const previousAccount = feedbackApi.listForms();
  clearAllCachedResources();
  const newAccount = feedbackApi.listForms();
  old.resolve(response({ forms: [{ id: 1 }] }));
  await previousAccount;
  const sameAccount = feedbackApi.listForms();
  expect(fetch).toHaveBeenCalledTimes(2);
  current.resolve(response({ forms: [{ id: 2 }] }));
  expect(await newAccount).toEqual({ forms: [{ id: 2 }] });
  expect(await sameAccount).toEqual({ forms: [{ id: 2 }] });
});

it('keeps the full dashboard report contract for analytics consumers', async () => {
  const report = { coverage: { assigned: 10, submitted: 7, rate: 70 }, groups: [], questionMetrics: [] };
  const fetch = vi.fn().mockResolvedValue(response({ analytics: report }));
  vi.stubGlobal('fetch', fetch);
  expect(await feedbackApi.insightsDashboard({ includeForms: true })).toEqual({ analytics: report });
  const url = new URL(fetch.mock.calls[0][0], 'http://localhost');
  expect(url.searchParams.get('includeForms')).toBe('1');
  expect(url.searchParams.has('classificationsOnly')).toBe(false);
});

it('does not join a read started before a successful feedback save', async () => {
  const old = deferred<ReturnType<typeof response>>();
  const fetch = vi.fn().mockImplementation((url: string) => {
    if (url.endsWith('/csrf/')) return Promise.resolve(response({ csrfToken: 'synthetic-token' }));
    if (url.endsWith('/forms/')) return old.promise;
    return Promise.resolve(response({ form: { id: 47, title: 'Saved title' } }));
  });
  vi.stubGlobal('fetch', fetch);
  const previousRead = feedbackApi.listForms();
  await feedbackApi.updateForm(47, { title: 'Saved title' });
  const refreshed = feedbackApi.listForms();
  expect(fetch.mock.calls.filter(([url]) => String(url).endsWith('/forms/'))).toHaveLength(2);
  old.resolve(response({ forms: [] }));
  await Promise.all([previousRead, refreshed]);
});

it('reuses a report for Back, bypasses on refresh and drops it after a write or account change', async () => {
  const fetch = vi.fn().mockImplementation(async (url: string) => url.endsWith('/csrf/')
    ? response({ csrfToken: 'synthetic' }) : response({ analytics: { groups: [] } }));
  vi.stubGlobal('fetch', fetch);
  const filters = { includeForms: true, classificationsOnly: true } as const;
  await feedbackApi.insightsDashboard(filters);
  await feedbackApi.insightsDashboard(filters);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch.mock.calls[0][0]).toContain('includeForms=1&classificationsOnly=1');
  await feedbackApi.insightsDashboard(filters, true);
  expect(fetch).toHaveBeenCalledTimes(2);
  await feedbackApi.duplicateForm(5);
  await feedbackApi.insightsDashboard(filters);
  clearAllCachedResources();
  await feedbackApi.insightsDashboard(filters);
  expect(fetch.mock.calls.filter(([url]) => url.includes('/analytics/insights/'))).toHaveLength(4);
});

it('requests a single form family including QR submissions only when selected', async () => {
  const fetch = vi.fn().mockResolvedValue(response({ responses: [] }));
  vi.stubGlobal('fetch', fetch);
  await feedbackApi.responses({ formId: 15, includeVersions: true, includeQrResponses: true });
  const params = new URL(fetch.mock.calls[0][0], 'http://localhost').searchParams;
  expect(Object.fromEntries(params)).toEqual({ formId: '15', includeQrResponses: '1', includeVersions: '1' });
});
