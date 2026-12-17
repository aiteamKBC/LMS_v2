import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { anchorOwnedTiming, flushOwnedTiming, flushOwnedTimingOnUnload, observeOwnedTiming, ownedClockLease } from '../ownedTiming';
import type { TimeTrackingSession } from '@/api/timeTracking';

let serial = 0;
let session: TimeTrackingSession;
let calls: { active: boolean; producer: string; intervals: [number, number][] }[];
beforeEach(() => {
  vi.useFakeTimers(); localStorage.clear(); calls = [];
  session = { timingProtocol: 1, sessionId: `owned-${++serial}`, trackingToken: 'signed', startedAt: new Date().toISOString(),
    countingMode: 'visible_page', learnerKind: 'commercial', learnerId: '201', activityKind: 'component', activityId: 'C1', csrfToken: 'csrf' };
  vi.stubGlobal('fetch', vi.fn(async (_url: string, options: RequestInit) => {
    calls.push(JSON.parse(String(options.body)));
    return { ok: true, json: async () => ({ sessionId: session.sessionId, verifiedSeconds: 15, elapsedMilliseconds: Math.floor(performance.now()) }) };
  }));
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

it('retains separate leases for simultaneously mounted views', async () => {
  const error = vi.fn();
  const first = ownedClockLease(session, error), second = ownedClockLease(session, error);
  await first.active(true); await second.active(true);
  const [a, b] = calls.map(c => c.producer);
  expect(a).not.toBe(b);
  first.close(); await flushOwnedTiming(session);
  expect(calls.filter(c => c.producer === a).at(-1)?.active).toBe(false);
  expect(calls.filter(c => c.producer === b).at(-1)?.active).toBe(true);
  await vi.advanceTimersByTimeAsync(30000);
  expect(calls.filter(c => c.producer === b).at(-1)?.active).toBe(true);
  second.close(); await flushOwnedTiming(session, false);
  expect(error).not.toHaveBeenCalled();
});

it('retains pending evidence on failure and retries the same intervals', async () => {
  anchorOwnedTiming(session);
  const start = performance.now();
  observeOwnedTiming(session, start, start + 5000);
  vi.mocked(fetch).mockRejectedValueOnce(new Error('offline'));
  await expect(flushOwnedTiming(session, false)).rejects.toThrow('offline');
  const keys = Object.keys(localStorage).filter(k => k.includes(session.sessionId));
  expect(JSON.parse(localStorage.getItem(keys[0])!)).toEqual([[0, 5000]]);
  await flushOwnedTiming(session, false);
  expect(calls.at(-1)?.intervals).toEqual([[0, 5000]]);
  expect(JSON.parse(localStorage.getItem(keys[0])!)).toEqual([]);
});

it('starts a keepalive checkpoint on unload without waiting for a cancellable heartbeat', async () => {
  let cancel!: (error: Error) => void;
  vi.mocked(fetch).mockImplementationOnce(() => new Promise((_resolve, reject) => { cancel = reject; }));
  const heartbeat = flushOwnedTiming(session, true).catch(() => undefined);
  anchorOwnedTiming(session);
  const start = performance.now();
  observeOwnedTiming(session, start, start + 9000);
  await flushOwnedTimingOnUnload(session);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(vi.mocked(fetch).mock.calls[1][1]?.keepalive).toBe(true);
  expect(calls.at(-1)).toMatchObject({ active: false, intervals: [[0, 9000]] });
  cancel(new Error('document unloaded')); await heartbeat;
  await flushOwnedTiming(session, false);
  expect(calls.at(-1)?.intervals).toEqual([]);
});

it('dispatches every refreshed producer on unload before waiting for an earlier empty producer', async () => {
  localStorage.setItem(`learner-owned-intervals:v1:${session.sessionId}:old`, '[]');
  anchorOwnedTiming(session);
  const start = performance.now();
  observeOwnedTiming(session, start, start + 6000);
  let finish!: (value: Response) => void;
  vi.mocked(fetch).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const checkpoint = flushOwnedTimingOnUnload(session);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(calls.at(-1)?.intervals).toEqual([[0, 6000]]);
  finish({ ok: true, json: async () => ({ sessionId: session.sessionId, verifiedSeconds: 0, elapsedMilliseconds: 0 }) } as Response);
  const receipt = await checkpoint;
  expect(receipt?.verifiedSeconds).toBe(15);
  expect(Object.keys(localStorage).filter(k => k.includes(session.sessionId)).every(k => localStorage.getItem(k) === '[]')).toBe(true);
});

it('does not dispatch queued, later or unload retries after a definitive signed-month response', async () => {
  anchorOwnedTiming(session);
  observeOwnedTiming(session, performance.now(), performance.now()+5000);
  vi.mocked(fetch).mockResolvedValueOnce({ ok: false, json: async () => ({ code: 'month_signed', error: 'Signed', reportingMonth: '2026-12' }) } as Response);
  const first = flushOwnedTiming(session, true).catch(error => error);
  const queued = flushOwnedTiming(session, true).catch(error => error);
  expect(await first).toMatchObject({ code: 'month_signed', reportingMonth: '2026-12' });
  expect(await queued).toMatchObject({ code: 'month_signed' });
  await expect(flushOwnedTimingOnUnload(session)).rejects.toMatchObject({ code: 'month_signed' });
  await expect(flushOwnedTiming(session, false)).rejects.toMatchObject({ code: 'month_signed' });
  expect(() => observeOwnedTiming(session, performance.now()+5000, performance.now()+10000)).toThrow('Signed');
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(Object.keys(localStorage).filter(k => k.includes(session.sessionId)).map(k => JSON.parse(localStorage.getItem(k)!))).toEqual([[[0,5000]]]);
});

it('coalesces slow page heartbeats and retains only the latest lease transition', async () => {
  session.activityKind = 'weekly_reading';
  let finish!: (value: Response) => void;
  vi.mocked(fetch).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const first = flushOwnedTiming(session, true);
  const pending = Array.from({ length: 20 }, () => flushOwnedTiming(session, true));
  const release = flushOwnedTiming(session, false);
  expect(fetch).toHaveBeenCalledTimes(1);
  finish({ ok: true, json: async () => ({ sessionId: session.sessionId, verifiedSeconds: 0, elapsedMilliseconds: 0 }) } as Response);
  await Promise.all([first, ...pending, release]);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(calls.at(-1)?.active).toBe(false);
});

it('keeps page evidence collected during a slow request for the next checkpoint', async () => {
  session.activityKind = 'weekly_reading'; anchorOwnedTiming(session);
  const start = performance.now(); observeOwnedTiming(session, start, start+5000, false);
  let finish!: (value: Response) => void;
  vi.mocked(fetch).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const first = flushOwnedTiming(session, true);
  observeOwnedTiming(session, start+5000, start+12000, false);
  const duplicate = flushOwnedTiming(session, true);
  finish({ ok: true, json: async () => ({ sessionId: session.sessionId, verifiedSeconds: 5, elapsedMilliseconds: 5000 }) } as Response);
  await Promise.all([first, duplicate]);
  expect(fetch).toHaveBeenCalledTimes(1);
  await flushOwnedTiming(session, true);
  expect(calls.at(-1)?.intervals).toEqual([[5000,12000]]);
});

it('does not send empty historical page producers again after repeated refreshes', async () => {
  session.activityKind = 'weekly_reading'; anchorOwnedTiming(session);
  for (let i=0;i<20;i++) localStorage.setItem(`learner-owned-intervals:v1:${session.sessionId}:old-${i}`, '[]');
  observeOwnedTiming(session, performance.now(), performance.now()+5000, false);
  await flushOwnedTiming(session, true);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(calls[0].intervals).toEqual([[0,5000]]);
  await flushOwnedTiming(session, true);
  expect(fetch).toHaveBeenCalledTimes(2); // one lease renewal, not one per old producer
});


it('serializes page unload after a keepalive renewal and persists intervals observed while pending', async () => {
  session.activityKind = 'weekly_reading'; anchorOwnedTiming(session);
  const start = performance.now(); observeOwnedTiming(session, start, start+5000, false);
  let finish!: (value: Response) => void;
  vi.mocked(fetch).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const renewal = flushOwnedTiming(session, true);
  observeOwnedTiming(session, start+5000, start+12000, false);
  const release = flushOwnedTimingOnUnload(session);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(vi.mocked(fetch).mock.calls[0][1]?.keepalive).toBe(true);
  expect(Object.keys(localStorage).some(key => localStorage.getItem(key)?.includes('12000'))).toBe(true);
  finish({ ok: true, json: async () => ({ sessionId: session.sessionId, verifiedSeconds: 5, elapsedMilliseconds: 5000 }) } as Response);
  await Promise.all([renewal, release]);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(calls.at(-1)).toMatchObject({ active: false, intervals: [[5000,12000]] });
  expect(vi.mocked(fetch).mock.calls[1][1]?.keepalive).toBe(true);
});
