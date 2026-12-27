import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchActiveAnnouncements } from './announcements';
import { clearAllCachedResources } from './cachedRequest';

const announcements = [{ id: 1, message: 'A public notice', backgroundColor: '#123456',
  startsAt: '2026-12-01T00:00:00Z', endsAt: '2026-12-03T00:00:00Z' }];
const response = () => ({ ok: true, status: 200, json: async () => ({ announcements }) }) as Response;

beforeEach(() => clearAllCachedResources());
afterEach(() => { clearAllCachedResources(); vi.unstubAllGlobals(); });

describe('Public announcement reads', () => {
  it('does not send login cookies and revalidates after a completed read', async () => {
    const fetch = vi.fn().mockImplementation(async () => response());
    vi.stubGlobal('fetch', fetch);
    expect(await fetchActiveAnnouncements()).toEqual(announcements);
    expect(await fetchActiveAnnouncements()).toEqual(announcements);
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(fetch.mock.calls[0]).toEqual(['/login_api/announcements/', expect.objectContaining({ credentials: 'omit' })]);
  });

  it('shares an in-flight read across an aborted effect and its remount', async () => {
    let finish!: (value: Response) => void;
    const fetch = vi.fn(() => new Promise<Response>(resolve => { finish = resolve; }));
    vi.stubGlobal('fetch', fetch);
    const controller = new AbortController();
    const first = fetchActiveAnnouncements(controller.signal);
    const aborted = expect(first).rejects.toMatchObject({ name: 'AbortError' });
    controller.abort();
    const second = fetchActiveAnnouncements();
    expect(fetch).toHaveBeenCalledTimes(1);
    finish(response());
    await aborted;
    expect(await second).toEqual(announcements);
  });

  it('retries after an error instead of caching an empty successful result', async () => {
    const fetch = vi.fn().mockResolvedValueOnce({ ok: false, status: 503 }).mockResolvedValue(response());
    vi.stubGlobal('fetch', fetch);
    await expect(fetchActiveAnnouncements()).rejects.toThrow('503');
    expect(await fetchActiveAnnouncements()).toEqual(announcements);
    expect(fetch).toHaveBeenCalledTimes(2);
  });
});
