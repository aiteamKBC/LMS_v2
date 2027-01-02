import type { TimeTrackingSession } from '@/api/timeTracking';
import { serializeTimingRequest } from './timingRequests';

type Span = [number, number];
export type TimingReceipt = { sessionId: string; verifiedSeconds: number; elapsedMilliseconds: number; weeklySeconds?: number; activityName?: string; pausedByActivity?: boolean;
  playbackPrepared?: boolean;
  leaseRemainingMilliseconds?: number; serverProcessingMilliseconds?: number; requestStartedAt?: number; receivedAt?: number };
const producer = crypto.randomUUID();
const anchors = new Map<string, { at: number; elapsed: number }>();
const last = new Map<string, number>();
const failures = new Map<string, Error>();
const closedMonths = new Map<string, Error>();
export function isClosedTimingMonth(error: unknown): error is Error & { code: string; reportingMonth?: string; recordingMonth?: string } {
  return error instanceof Error && ['month_signed', 'month_locked', 'month_finalized'].includes(String((error as { code?: string }).code));
}
const observedAt = new Map<string, number>();
const managed = new Map<string, number>();
const endingVisits = new Set<string>();
const pageSaves = new Map<string, { active: boolean; revision: number; promise: Promise<TimingReceipt | undefined> }>();
const key = (session: TimeTrackingSession) => `learner-owned-intervals:v1:${session.sessionId}:${producer}`;
const acknowledgedKey = (storedKey: string) => storedKey.replace('learner-owned-intervals:', 'learner-owned-ack:');

export function anchorOwnedTiming(session: TimeTrackingSession, elapsed = 0) {
  if (session.timingProtocol === 1 && !anchors.has(session.sessionId)) anchors.set(session.sessionId, { at: performance.now(), elapsed });
}

function readStored(storedKey: string): Span[] {
  const value: unknown = JSON.parse(localStorage.getItem(storedKey) || '[]');
  if (!Array.isArray(value) || value.some(p => !Array.isArray(p) || p.length !== 2 || p.some(n => !Number.isSafeInteger(n)) || p[0] < 0 || p[1] <= p[0])) {
    throw new Error('Your timing evidence could not be read. Keep this page open and retry.');
  }
  const acknowledged = Number(localStorage.getItem(acknowledgedKey(storedKey)) || 0);
  if (!Number.isSafeInteger(acknowledged) || acknowledged < 0) throw new Error('Your timing receipt needs review. Your draft is kept.');
  return (value as Span[]).filter(([, b]) => b > acknowledged).map(([a, b]) => [Math.max(a, acknowledged), b]);
}

export function observeOwnedTiming(session: TimeTrackingSession | null, start: number, end: number, automaticallyFlush = true) {
  if (session?.timingProtocol !== 1) return;
  const closed = closedMonths.get(session.sessionId);
  if (closed) throw closed;
  const anchor = anchors.get(session.sessionId);
  if (!anchor) throw new Error('Reconnect study timing before continuing.');
  const a = Math.max(0, Math.floor(anchor.elapsed + start - anchor.at));
  const b = Math.floor(anchor.elapsed + end - anchor.at);
  if (b <= a) return;
  const spans = readStored(key(session)), tail = spans.at(-1);
  if (tail && a <= tail[1]) tail[1] = Math.max(tail[1], b);
  else spans.push([a, b]);
  localStorage.setItem(key(session), JSON.stringify(spans));
  observedAt.set(session.sessionId, performance.now());
  if (automaticallyFlush && performance.now() - (last.get(session.sessionId) ?? 0) >= 15000) {
    last.set(session.sessionId, performance.now());
    void flushOwnedTiming(session).catch(error => failures.set(session.sessionId, error));
  }
  const failure = failures.get(session.sessionId);
  if (failure) throw failure;
}

/** Display-only pending evidence. Credits always come from server receipts. */
export function pendingOwnedTimingMilliseconds(session: TimeTrackingSession): number {
  const spans: Span[] = Object.keys(localStorage)
    .filter(k => k.startsWith(`learner-owned-intervals:v1:${session.sessionId}:`))
    .flatMap(readStored)
    .sort(([a], [b]) => a-b);
  let end = 0, total = 0;
  for (const [a,b] of spans) { total += Math.max(0, b-Math.max(a,end)); end = Math.max(end,b); }
  return total;
}

export function flushOwnedTiming(session: TimeTrackingSession, active = !managed.has(session.sessionId) && performance.now() - (observedAt.get(session.sessionId) ?? -Infinity) < 2000, participant = producer): Promise<TimingReceipt | undefined> {
  return sendOwnedTiming(session, active, participant);
}

/** Departure shares the learner queue. If the document closes before its
 * release can run, unacknowledged intervals remain persisted for recovery. */
export function flushOwnedTimingOnUnload(session: TimeTrackingSession): Promise<TimingReceipt | undefined> {
  return sendOwnedTiming(session, false, producer);
}

/** Closing a weekly visit freezes its qualification; later visits cannot release it. */
export function finishOwnedTimingVisit(session: TimeTrackingSession): Promise<TimingReceipt | undefined> {
  if (session.activityKind !== 'weekly_reading' || endingVisits.has(session.sessionId)) return Promise.resolve(undefined);
  endingVisits.add(session.sessionId);
  return sendOwnedTiming(session, false, producer);
}

function sendOwnedTiming(session: TimeTrackingSession, active: boolean, participant: string): Promise<TimingReceipt | undefined> {
  // Coalesce each clock's repeated heartbeat, retaining its latest lease
  // transition. Different producers still own independent leases.
  const id = `${session.sessionId}:${participant}`;
  const existing = pageSaves.get(id);
  if (existing) { existing.active = active; existing.revision += 1; return existing.promise; }
  const state = { active, revision: 0, promise: undefined as unknown as Promise<TimingReceipt | undefined> };
  state.promise = (async () => {
    let receipt: TimingReceipt | undefined, sent: boolean, revision: number, sentEnd: boolean;
    do {
      sent = state.active;
      revision = state.revision;
      sentEnd = endingVisits.has(session.sessionId);
      receipt = await sendOwnedTimingBatch(session, sent, participant);
    } while (sent !== state.active || sentEnd !== endingVisits.has(session.sessionId) || (revision !== state.revision && pendingOwnedTimingMilliseconds(session) > 0));
    return receipt;
  })();
  pageSaves.set(id, state);
  void state.promise.finally(() => { if (pageSaves.get(id) === state) pageSaves.delete(id); }).catch(() => undefined);
  return state.promise;
}

function sendOwnedTimingBatch(session: TimeTrackingSession, active: boolean, participant: string): Promise<TimingReceipt | undefined> {
  if (session.timingProtocol !== 1) return Promise.resolve(undefined);
  const closed = closedMonths.get(session.sessionId);
  if (closed) return Promise.reject(closed);
  const pending = serializeTimingRequest(session.learnerKind, session.learnerId, async () => {
    const closed = closedMonths.get(session.sessionId);
    if (closed) throw closed; // Also stop saves queued before the definitive response.
    // Recover unsent evidence from earlier visits/producers too. The server
    // unions intervals transactionally; retries and concurrent uploads are safe.
    const keys = Object.keys(localStorage).filter(k => k.startsWith(`learner-owned-intervals:v1:${session.sessionId}:`))
      .filter(k => readStored(k).length > 0);
    let receipt: TimingReceipt | undefined;
    for (const storedKey of keys.length ? keys : [key(session)]) {
      const spans = readStored(storedKey);
      for (let index = 0; index < Math.max(1, spans.length); index += 256) {
        const send = async () => {
          const closed = closedMonths.get(session.sessionId);
          if (closed) throw closed;
          const requestStartedAt = performance.now();
          const response = await fetch(`/learner_api/time-tracking/ownership/?kind=${encodeURIComponent(session.learnerKind || '')}&learnerId=${encodeURIComponent(session.learnerId || '')}`, {
            method: 'POST', credentials: 'include', keepalive: session.activityKind === 'weekly_reading' || !active,
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': session.csrfToken || '', 'X-Requested-With': 'XMLHttpRequest' },
            body: JSON.stringify({ trackingToken: session.trackingToken, activityKind: session.activityKind,
              activityId: session.activityId, intervals: spans.slice(index, index + 256), active, producer: participant,
              ...(endingVisits.has(session.sessionId) ? { endVisit: true } : {}) }),
          });
          const data = await response.json();
          if (!response.ok) {
            const error = Object.assign(new Error(data.error || 'Your study time could not be saved. Your draft is kept.'),
              { code: data.code, status: response.status, reportingMonth: data.reportingMonth, recordingMonth: data.recordingMonth });
            if (isClosedTimingMonth(error)) closedMonths.set(session.sessionId, error);
            throw error;
          }
          if (data.sessionId !== session.sessionId || !Number.isSafeInteger(data.verifiedSeconds) || data.verifiedSeconds < 0 || !Number.isSafeInteger(data.elapsedMilliseconds)) {
            throw new Error('The LMS did not confirm your study time. Your draft is kept.');
          }
          if (!receipt || data.verifiedSeconds >= receipt.verifiedSeconds) receipt = session.activityKind === 'weekly_reading'
            ? { ...data, requestStartedAt, receivedAt: performance.now() } : data;
        };
        await send();
      }
      const sentEnd = spans.at(-1)?.[1] ?? 0;
      const clearAcknowledged = () => {
        // Never rewrite another tab's producer buffer while it may append.
        // A separate receipt watermark cannot erase intervals after sentEnd.
        const ackKey = acknowledgedKey(storedKey);
        localStorage.setItem(ackKey, String(Math.max(Number(localStorage.getItem(ackKey) || 0), sentEnd)));
      };
      clearAcknowledged();
    }
    failures.delete(session.sessionId);
    window.dispatchEvent(new CustomEvent('learner-owned-time-saved', { detail: receipt }));
    return receipt;
  });
  return pending;
}

/** Each mounted clock owns its own lease; stopping one cannot stop another. */
export function ownedClockLease(session: TimeTrackingSession, onError: (error: Error) => void) {
  const participant = crypto.randomUUID();
  let heartbeat: ReturnType<typeof setInterval> | undefined;
  let closed = false;
  managed.set(session.sessionId, (managed.get(session.sessionId) || 0) + 1);
  const active = async (enabled: boolean) => {
    if (heartbeat) clearInterval(heartbeat);
    heartbeat = undefined;
    if (closed) return;
    if (enabled) heartbeat = setInterval(() => {
      void flushOwnedTiming(session, true, participant).catch(onError);
    }, 30000);
    const receipt = await flushOwnedTiming(session, enabled, participant);
    anchorOwnedTiming(session, receipt?.elapsedMilliseconds ?? 0);
  };
  const close = () => {
    if (closed) return;
    void active(false).catch(onError);
    closed = true;
    const remaining = (managed.get(session.sessionId) || 1) - 1;
    if (remaining) managed.set(session.sessionId, remaining);
    else { managed.delete(session.sessionId); observedAt.delete(session.sessionId); }
  };
  return { active, close };
}
