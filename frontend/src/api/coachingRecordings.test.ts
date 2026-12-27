import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearAllCachedResources } from './cachedRequest';
import { loadCoachingCalendar, CoachingCoachNotFoundError, type CoachingCalendar } from './coachingRecordings';

const query = { start: '2026-12-02', end: '2026-12-02', timeZone: 'Europe/London' };
const directory: CoachingCalendar = {
  ...query, scope: 'all', coaches: [{ email: 'coach@example.test', name: 'Coach' }],
  learners: [], meetings: [], lmsOnly: [], cancelledBookings: [], errors: [], partial: false,
  coverage: { checkedCoachEmails: [], totalCoaches: 1, nextOffset: 0 },
};
const response = (data: CoachingCalendar) => ({ ok: true, status: 200, json: async () => data }) as Response;

beforeEach(() => clearAllCachedResources());
afterEach(() => { clearAllCachedResources(); vi.unstubAllGlobals(); });

describe('Coach calendar directory reads', () => {
  it('distinguishes a removed coach from access denial for the remembered selection fallback', async () => {
    const fetch = vi.fn().mockResolvedValueOnce({ ok: false, status: 404,
      json: async () => ({ code: 'not_found', error: 'Coach not found.' }) })
      .mockResolvedValueOnce({ ok: false, status: 403 });
    vi.stubGlobal('fetch', fetch);
    await expect(loadCoachingCalendar({ ...query, coachEmail: 'removed@example.test' }, undefined, { background: true }))
      .rejects.toBeInstanceOf(CoachingCoachNotFoundError);
    await expect(loadCoachingCalendar({ ...query, coachEmail: 'removed@example.test' }, undefined, { background: true }))
      .rejects.toThrow('You do not have access');
  });

  it('shares a pending directory request across effect cleanup and remount', async () => {
    let finish!: (value: Response) => void;
    const fetch = vi.fn<typeof globalThis.fetch>(() => new Promise<Response>(resolve => { finish = resolve; }));
    vi.stubGlobal('fetch', fetch);
    const controller = new AbortController();
    const first = loadCoachingCalendar(query, controller.signal, { directoryOnly: true });
    const cancelled = expect(first).rejects.toMatchObject({ name: 'AbortError' });
    controller.abort();
    const second = loadCoachingCalendar(query, undefined, { directoryOnly: true });
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0]?.[1]?.signal?.aborted).toBe(false);
    finish(response(directory));
    await cancelled;
    await expect(second).resolves.toEqual(directory);
  });

  it('revalidates completed reads and rejects revoked access', async () => {
    const fetch = vi.fn().mockResolvedValueOnce(response(directory))
      .mockResolvedValueOnce({ ok: false, status: 403 });
    vi.stubGlobal('fetch', fetch);
    await loadCoachingCalendar(query, undefined, { directoryOnly: true });
    await expect(loadCoachingCalendar(query, undefined, { directoryOnly: true }))
      .rejects.toThrow('You do not have access');
    expect(fetch).toHaveBeenCalledTimes(2);
  });
});
