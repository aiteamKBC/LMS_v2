import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { serializeTimingRequest } from '@/lib/timingRequests';
import { Clock, Pause } from 'lucide-react';
import type { TimeTrackingSession } from '@/api/timeTracking';
import { anchorOwnedTiming, flushOwnedTiming, flushOwnedTimingOnUnload, isClosedTimingMonth, observeOwnedTiming, pendingOwnedTimingMilliseconds, type TimingReceipt } from '@/lib/ownedTiming';

export function StudioWeeklyReadingTimer({ kind, learnerId, moduleId, weekId, paused, onSaved }: {
  kind: string; learnerId: string; moduleId: string; weekId: string; paused: boolean; onSaved?: () => void;
}) {
  const [seconds, setSeconds] = useState(0), [running, setRunning] = useState(false), [error, setError] = useState('');
  const [name, setName] = useState('Weekly reading');
  const [closedMonth, setClosedMonth] = useState(false);
  const [retry, setRetry] = useState(0);
  const pausedRef = useRef(paused);
  const pauseChanged = useRef<((value: boolean) => void) | null>(null);
  useLayoutEffect(() => {
    if (pauseChanged.current) pauseChanged.current(paused);
    else pausedRef.current = paused;
  }, [paused]);
  const savedRef = useRef(onSaved); savedRef.current = onSaved;
  useEffect(() => {
    let disposed = false, session: TimeTrackingSession | null = null, blocked = false, stopped = false, connected = false;
    let confirmedSeconds = 0;
    let verifiedSeconds = -1;
    let receiptElapsed = -1, leaseDeadline = 0, renewAt = Infinity;
    let saving: Promise<void> | null = null;
    setClosedMonth(false);
    setRunning(false);
    let lastActivity = performance.now(), lastTick = performance.now();
    let visible = !document.hidden, focused = document.hasFocus(), eligible = false, suspended = false;
    const activityId = `week:${moduleId}:${weekId}`;
    const storageKey = `studio:weekly-reading:v1:${kind}:${learnerId}:${activityId}`;
    const active = () => !stopped && !pausedRef.current && visible && focused && !suspended && performance.now()-lastActivity < 60000;
    const display = () => {
      if (!disposed && session) setSeconds(confirmedSeconds + (blocked || stopped ? 0 : Math.floor(pendingOwnedTimingMilliseconds(session)/1000)));
    };
    const failed = (failure: unknown) => {
      if (disposed) return;
      if (isClosedTimingMonth(failure)) {
        stopped = true; eligible = false; setRunning(false); setClosedMonth(true);
        setSeconds(confirmedSeconds);
        const month = failure.reportingMonth ? ` for ${failure.reportingMonth}` : '';
        const state = failure.code === 'month_signed' ? 'signed' : failure.code === 'month_locked' ? 'locked' : 'finalized';
        setError(`Reading time is paused because the monthly log${month} is ${state}. No time was changed. Your unsaved draft is retained for review; automatic retries have stopped.`);
      } else {
        const status = (failure as { status?: number })?.status;
        const busy = (failure as { code?: string })?.code === 'timing_busy';
        if (status && status >= 400 && status < 500 && status !== 429 && !busy) {
          stopped = true; eligible = false; leaseDeadline = 0; setRunning(false);
        }
        renewAt = performance.now()+15000;
        setError(failure instanceof Error ? failure.message : 'Reading time could not be saved. Your draft is kept.');
      }
    };
    const received = (receipt: TimingReceipt | undefined) => {
      if (!disposed && !stopped && receipt && receipt.verifiedSeconds >= verifiedSeconds && receipt.elapsedMilliseconds >= receiptElapsed) {
        receiptElapsed = receipt.elapsedMilliseconds;
        verifiedSeconds = receipt.verifiedSeconds;
        blocked = receipt.pausedByActivity === true;
        const receivedAt = receipt.receivedAt ?? performance.now();
        const sentAt = receipt.requestStartedAt ?? receivedAt;
        const roundTrip = Math.max(0, receivedAt-sentAt);
        // The response reports the server lease remaining after SQL/commit.
        // Subtract unaccounted transport time conservatively, and leave at
        // least 35 seconds for a 30-second renewal plus scheduling headroom.
        const transport = Math.max(0, roundTrip-(receipt.serverProcessingMilliseconds ?? 0));
        leaseDeadline = receivedAt+Math.max(0, (receipt.leaseRemainingMilliseconds ?? 90000)-transport);
        renewAt = Math.max(receivedAt+1000, Math.min(sentAt+60000, leaseDeadline-Math.max(35000, roundTrip+5000)));
        const wasEligible = eligible;
        eligible = connected && active() && performance.now() < leaseDeadline;
        if (eligible && !wasEligible) lastTick = performance.now();
        setRunning(eligible && !blocked);
        confirmedSeconds = receipt.weeklySeconds ?? 0;
        display(); setName(receipt.activityName || 'Weekly reading'); setError('');
        savedRef.current?.();
      }
    };
    const save = async (enabled: boolean) => {
      if (!session || !connected || stopped || suspended) return;
      try {
        received(await flushOwnedTiming(session, enabled));
      } catch (failure) { failed(failure); }
    };
    const tick = (checkpoint = true) => {
      const now = performance.now();
      const wasEligible = eligible;
      if (session && eligible && now-lastTick <= 2000) {
        try { observeOwnedTiming(session, lastTick, Math.min(now, leaseDeadline, lastActivity+60000), false); display(); }
        catch (failure) { failed(failure); }
      }
      lastTick = now;
      // Observe foreground eligibility continuously. Only the server can decide
      // when another device's activity stopped; a stale receipt must not erase
      // eligible observations after that release. Ownership still excludes them.
      eligible = connected && active() && now < leaseDeadline;
      if (!disposed) setRunning(eligible && !blocked);
      if (connected && active() && now >= leaseDeadline && !stopped && !disposed) {
        setError('The verified timing lease has expired. Your draft is retained; reconnecting.');
      }
      if (checkpoint && wasEligible && !active()) void save(false);
      if (checkpoint && connected && active() && !saving && now >= renewAt) {
        renewAt = Infinity;
        saving = save(true).finally(() => { saving = null; });
      }
    };
    const interact = () => { lastActivity = performance.now(); };
    pauseChanged.current = value => {
      tick(false); // Close the previous state at the transition, not the next tick.
      pausedRef.current = value;
      if (value) leaseDeadline = 0;
      eligible = connected && active() && performance.now() < leaseDeadline;
      setRunning(eligible && !blocked);
      void save(active());
    };
    const visibility = () => {
      const next = !document.hidden;
      if (visible === next) return;
      tick(false); visible = next;
      if (!visible) leaseDeadline = 0;
      eligible = connected && active() && performance.now() < leaseDeadline; void save(active());
    };
    const blur = () => { if (!focused) return; tick(false); focused = false; eligible = false; leaseDeadline = 0; void save(false); };
    const focus = () => {
      if (focused && !suspended) return;
      focused = true; interact(); lastTick = performance.now();
      eligible = connected && active() && performance.now() < leaseDeadline; void save(active());
    };
    const hide = () => {
      tick(false); suspended = true; eligible = false;
      if (session && !stopped) void flushOwnedTimingOnUnload(session).then(received).catch(failure => {
        failed(failure);
        // Unacknowledged intervals remain available for recovery on the next visit.
        console.warn('Reading checkpoint deferred:', failure.message);
      });
    };
    const show = () => { if (!suspended) return; suspended = false; focused = false; focus(); };
    const connect = async () => {
      const endpoint = `/learner_api/studio-reading/${kind}/${encodeURIComponent(learnerId)}/`;
      const csrfResponse = await fetch(endpoint, { credentials: 'include' });
      const csrf = await csrfResponse.json();
      if (!csrfResponse.ok) throw new Error(csrf.error || 'Reading time could not connect.');
      if (disposed) return;
      const stored = localStorage.getItem(storageKey);
      if (stored) session = { ...JSON.parse(stored), csrfToken: csrf.csrfToken };
      else {
        const response = await serializeTimingRequest(kind, learnerId, () => fetch(endpoint, { method: 'POST', credentials: 'include',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf.csrfToken },
          body: JSON.stringify({ activityId, timingProtocol: 1 }) }));
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Reading time could not start.');
        session = data;
        localStorage.setItem(storageKey, JSON.stringify(session));
      }
      if (!session || session.timingProtocol !== 1 || session.activityId !== activityId) throw new Error('Your reading draft needs review. It has been retained.');
      const receipt = await flushOwnedTiming(session, !disposed && active());
      anchorOwnedTiming(session, receipt?.elapsedMilliseconds ?? 0);
      if (!disposed) {
        connected = true;
        received(receipt);
        lastTick = performance.now(); eligible = active() && lastTick < leaseDeadline; setRunning(eligible && !blocked);
      }
    };
    void connect().catch(failed);
    const timer = window.setInterval(tick, 1000);
    document.addEventListener('visibilitychange', visibility);
    document.addEventListener('pointerdown', interact); document.addEventListener('keydown', interact); window.addEventListener('scroll', interact, { passive: true });
    window.addEventListener('blur', blur); window.addEventListener('focus', focus); window.addEventListener('pagehide', hide); window.addEventListener('pageshow', show);
    return () => {
      tick(false); disposed = true; eligible = false;
      pauseChanged.current = null;
      if (session && !stopped && !suspended) void flushOwnedTiming(session, false).catch(failure => { /* Evidence remains in localStorage for retry. */ console.warn('Reading checkpoint deferred:', failure.message); });
      window.clearInterval(timer); document.removeEventListener('visibilitychange', visibility);
      document.removeEventListener('pointerdown', interact); document.removeEventListener('keydown', interact); window.removeEventListener('scroll', interact);
      window.removeEventListener('blur', blur); window.removeEventListener('focus', focus); window.removeEventListener('pagehide', hide); window.removeEventListener('pageshow', show);
    };
  }, [kind, learnerId, moduleId, weekId, retry]);
  const clock = [Math.floor(seconds/3600), Math.floor(seconds/60)%60, seconds%60].map(v => String(v).padStart(2, '0')).join(':');
  const Icon = running ? Clock : Pause;
  return <section aria-label="Page time" className="relative flex flex-wrap items-center justify-between gap-3 rounded-lg border border-primary/15 bg-sage px-4 py-3 text-foreground">
    <div><p className="flex items-center gap-2 text-sm font-semibold text-primary"><Icon size={16} aria-hidden="true" />Page time<span className="text-xs font-normal">{running ? 'Running' : 'Paused'}</span></p>
      <p className="text-xs text-muted-foreground">{name}</p>
      {error && <p role="alert" className="text-xs">{error} {!closedMonth && <button onClick={() => setRetry(v => v+1)}>Retry</button>}</p>}</div>
    <span role="timer" aria-label="Recorded reading time" aria-live="off" title="Includes active time awaiting server verification." className="font-mono text-2xl font-semibold tabular-nums tracking-tight text-primary">{clock}</span>
  </section>;
}
