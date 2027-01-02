import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { TimeTrackingSession } from '@/api/timeTracking';

const session = (id: string, activityKind: TimeTrackingSession['activityKind'] = 'weekly_reading'): TimeTrackingSession => ({
  sessionId: id, trackingToken: `signed:${id}`, startedAt: '2026-12-29T10:00:00Z', countingMode: 'visible_page',
  timingProtocol: 1, learnerKind: 'commercial', learnerId: '201', activityKind, activityId: `activity:${id}`, csrfToken: 'synthetic',
});
const stored = (id: string) => `learner-owned-intervals:v1:${id}:earlier-producer`;
const receipt = (id: string, seconds = 1) => new Response(JSON.stringify({ sessionId: id, verifiedSeconds: seconds,
  elapsedMilliseconds: seconds * 1000, weeklySeconds: seconds }), { status: 200 });
const deferred = <T,>() => {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
};

vi.mock('@/lib/personalLearning', () => ({
  learningFetch: (url: string, init?: RequestInit) => fetch(url, init),
}));

beforeEach(() => {
  vi.resetModules(); localStorage.clear();
  Object.defineProperty(navigator, 'locks', { configurable: true, value: undefined });
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it('sends a final visit closure even when an inactive checkpoint is already in flight', async () => {
  const first = deferred<Response>();
  const fetcher = vi.fn().mockReturnValueOnce(first.promise).mockImplementation(() => Promise.resolve(receipt('closing')));
  vi.stubGlobal('fetch', fetcher);
  const { flushOwnedTiming, finishOwnedTimingVisit } = await import('./ownedTiming');
  const current = session('closing');
  const pending = flushOwnedTiming(current, false);
  const closing = finishOwnedTimingVisit(current);
  first.resolve(receipt('closing'));
  await Promise.all([pending, closing]);
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(JSON.parse(fetcher.mock.calls[1][1].body)).toMatchObject({ active: false, endVisit: true });
  await finishOwnedTimingVisit(current);
  expect(fetcher).toHaveBeenCalledTimes(2);
});

it('serializes Studio and Tab activity observations for the same learner', async () => {
  const first = deferred<Response>();
  const fetcher = vi.fn().mockReturnValueOnce(first.promise).mockResolvedValueOnce(receipt('activity'));
  vi.stubGlobal('fetch', fetcher);
  const { flushOwnedTiming } = await import('./ownedTiming');
  const a = flushOwnedTiming(session('page'), true);
  const b = flushOwnedTiming(session('activity', 'component'), true);
  expect(fetcher).toHaveBeenCalledTimes(1);
  first.resolve(receipt('page'));
  await Promise.all([a, b]);
  expect(fetcher).toHaveBeenCalledTimes(2);
});

it('shares the queue with activity start and persistent checkpoint without a nested queue deadlock', async () => {
  const first = deferred<Response>();
  const activity = { ...session('activity', 'component'), persistent: true };
  const urls: string[] = [];
  let inFlight = 0, maximum = 0;
  const fetcher = vi.fn(async (url: string) => {
    urls.push(url); inFlight += 1; maximum = Math.max(maximum, inFlight);
    try {
      if (urls.length === 1) return await first.promise;
      if (url.includes('/start/')) return new Response(JSON.stringify(activity));
      if (url.includes('/checkpoint/')) return new Response(JSON.stringify({ ...activity, savedSeconds: 10, elapsedMilliseconds: 10000 }));
      return receipt('activity', 10);
    } finally { inFlight -= 1; }
  });
  vi.stubGlobal('fetch', fetcher);
  const { flushOwnedTiming } = await import('./ownedTiming');
  const { startTimeTracking, checkpointTimeTracking } = await import('@/api/timeTracking');
  const page = flushOwnedTiming(session('page'), true);
  const start = startTimeTracking('component', activity.activityId!, 'commercial', '201', 'visible_page');
  const checkpoint = checkpointTimeTracking(activity, 'component', activity.activityId!, 'commercial', '201', 10);
  expect(fetcher).toHaveBeenCalledTimes(1);
  first.resolve(receipt('page'));
  const [, started, saved] = await Promise.all([page, start, checkpoint]);
  expect(started.trackingToken).toBe(activity.trackingToken);
  expect(saved.savedSeconds).toBe(10);
  expect(maximum).toBe(1);
  expect(urls.map(url => url.split('/').at(-2))).toEqual(['ownership', 'start', 'ownership', 'checkpoint']);
});

it('coalesces repeated activity heartbeats and sends the latest release after the pending save', async () => {
  const first = deferred<Response>();
  const fetcher = vi.fn().mockReturnValueOnce(first.promise).mockResolvedValue(receipt('activity'));
  vi.stubGlobal('fetch', fetcher);
  const { flushOwnedTiming, flushOwnedTimingOnUnload } = await import('./ownedTiming');
  const activity = session('activity', 'video');
  const requests = [flushOwnedTiming(activity, true)];
  for (let i = 0; i < 30; i += 1) requests.push(flushOwnedTiming(activity, true));
  requests.push(flushOwnedTimingOnUnload(activity));
  expect(fetcher).toHaveBeenCalledTimes(1);
  first.resolve(receipt('activity'));
  await Promise.all(requests);
  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(fetcher.mock.calls.map(([, init]) => JSON.parse(init.body).active)).toEqual([true, false]);
});

it('does not let a receipt overwrite a producer append from another tab', async () => {
  const response = deferred<Response>();
  vi.stubGlobal('fetch', vi.fn(() => response.promise));
  const { flushOwnedTiming, pendingOwnedTimingMilliseconds } = await import('./ownedTiming');
  localStorage.setItem(stored('page'), JSON.stringify([[0, 1000]]));
  const save = flushOwnedTiming(session('page'), false);
  localStorage.setItem(stored('page'), JSON.stringify([[0, 2000]]));
  response.resolve(receipt('page'));
  await save;
  expect(JSON.parse(localStorage.getItem(stored('page'))!)).toEqual([[0, 2000]]);
  expect(pendingOwnedTimingMilliseconds(session('page'))).toBe(1000);
});

it('a finish flush waits for newly requested intervals as well as the earlier in-flight batch', async () => {
  const first = deferred<Response>();
  const fetcher = vi.fn().mockReturnValueOnce(first.promise).mockResolvedValueOnce(receipt('activity', 2));
  vi.stubGlobal('fetch', fetcher);
  const { flushOwnedTiming, pendingOwnedTimingMilliseconds } = await import('./ownedTiming');
  const activity = session('activity', 'component');
  localStorage.setItem(stored('activity'), JSON.stringify([[0, 1000]]));
  const initial = flushOwnedTiming(activity, false);
  localStorage.setItem(stored('activity'), JSON.stringify([[0, 2000]]));
  const finish = flushOwnedTiming(activity, false);
  first.resolve(receipt('activity'));
  await Promise.all([initial, finish]);
  expect(fetcher.mock.calls.map(([, init]) => JSON.parse(init.body).intervals)).toEqual([[[0, 1000]], [[1000, 2000]]]);
  expect(pendingOwnedTimingMilliseconds(activity)).toBe(0);
});

it('retains every interval on timing_busy and replays the same signed request on explicit retry', async () => {
  const fetcher = vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({ error: 'Busy', code: 'timing_busy' }), { status: 409 }))
    .mockResolvedValueOnce(receipt('page'));
  vi.stubGlobal('fetch', fetcher);
  const { flushOwnedTiming, pendingOwnedTimingMilliseconds } = await import('./ownedTiming');
  localStorage.setItem(stored('page'), JSON.stringify([[0, 1000]]));
  await expect(flushOwnedTiming(session('page'), false)).rejects.toMatchObject({ code: 'timing_busy', status: 409 });
  expect(pendingOwnedTimingMilliseconds(session('page'))).toBe(1000);
  await flushOwnedTiming(session('page'), false);
  expect(fetcher.mock.calls[0][1].body).toBe(fetcher.mock.calls[1][1].body);
  expect(pendingOwnedTimingMilliseconds(session('page'))).toBe(0);
});

it('retains partial multi-batch evidence on failure and sends all batches sequentially on recovery', async () => {
  let active = 0, maximum = 0, calls = 0;
  const fetcher = vi.fn(async () => {
    active += 1; maximum = Math.max(maximum, active); calls += 1;
    await Promise.resolve(); active -= 1;
    return calls === 2 ? new Response(JSON.stringify({ error: 'Unavailable' }), { status: 503 }) : receipt('page', 30);
  });
  vi.stubGlobal('fetch', fetcher);
  const { flushOwnedTimingOnUnload, pendingOwnedTimingMilliseconds } = await import('./ownedTiming');
  localStorage.setItem(stored('page'), JSON.stringify(Array.from({ length: 300 }, (_, n) => [n * 200, n * 200 + 100])));
  await expect(flushOwnedTimingOnUnload(session('page'))).rejects.toMatchObject({ status: 503 });
  expect(pendingOwnedTimingMilliseconds(session('page'))).toBe(30000);
  await flushOwnedTimingOnUnload(session('page'));
  expect(maximum).toBe(1);
  expect(calls).toBe(4);
  expect(pendingOwnedTimingMilliseconds(session('page'))).toBe(0);
});

it('uses a shared browser lock across independent module instances and keeps learners separate', async () => {
  const tails = new Map<string, Promise<unknown>>();
  const request = vi.fn((name: string, send: () => Promise<unknown>) => {
    const next = (tails.get(name) || Promise.resolve()).then(send);
    tails.set(name, next); return next;
  });
  Object.defineProperty(navigator, 'locks', { configurable: true, value: { request } });
  const firstTab = await import('./timingRequests');
  vi.resetModules();
  const secondTab = await import('./timingRequests');
  const gate = deferred<void>(), events: string[] = [];
  const first = firstTab.serializeTimingRequest('commercial', '201', async () => { events.push('first'); await gate.promise; });
  const second = secondTab.serializeTimingRequest('apprenticeship', '201', async () => { events.push('second'); });
  await secondTab.serializeTimingRequest('commercial', '202', async () => { events.push('other'); });
  expect(events).toEqual(['first', 'other']);
  gate.resolve(); await Promise.all([first, second]);
  expect(events).toEqual(['first', 'other', 'second']);
  expect(request.mock.calls.map(([name]) => name)).toEqual(['lms-timing:learner:201', 'lms-timing:learner:201', 'lms-timing:learner:202']);
});
