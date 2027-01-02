import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { serializeTimingRequest } from '@/lib/timingRequests';
import { CalendarDays, Clock, Pause } from 'lucide-react';
import { CompletionTimeDialog } from '@/components/feature/CompletionTimeDialog';
import type { WorkingHoursHoliday } from '@/lib/componentAccessWindow';
import type { WorkingRuleReason } from '@/lib/completionValidation';

type ReadingDate = { recordingDay: string; dateRequired: boolean; holidays: WorkingHoursHoliday[]; validation?: { reason: WorkingRuleReason; holidayName: string; message: string } };
type ReadingSession = TimeTrackingSession & { readingDay?: string; readingPolicy?: number; readingDeclaredAt?: string | null; readingRequestedAt?: string | null };
type ReadingReceipt = TimingReceipt & { weeklyObservedSeconds?: number; visitSeconds?: number; pendingRequiredActivity?: boolean; bridgeSaved?: boolean };
const WEEKLY_LIMIT = 15 * 60;
import type { TimeTrackingSession } from '@/api/timeTracking';
import { anchorOwnedTiming, finishOwnedTimingVisit, flushOwnedTiming, isClosedTimingMonth, observeOwnedTiming, pendingOwnedTimingMilliseconds, type TimingReceipt } from '@/lib/ownedTiming';

export function StudioWeeklyReadingTimer({ kind, learnerId, moduleId, weekId, paused, onSaved }: {
  kind: string; learnerId: string; moduleId: string; weekId: string; paused: boolean; onSaved?: () => void;
}) {
  const [seconds, setSeconds] = useState(0), [running, setRunning] = useState(false), [error, setError] = useState('');
  const [name, setName] = useState('Weekly reading');
  const [closedMonth, setClosedMonth] = useState(false);
  const [retry, setRetry] = useState(0);
  const [pendingRequired, setPendingRequired] = useState(false);
  const [weeklyLimitReached, setWeeklyLimitReached] = useState(false);
  const [datePrompt, setDatePrompt] = useState<ReadingDate | null>(null);
  const [closedDate, setClosedDate] = useState(false);
  const [declaredAt, setDeclaredAt] = useState<string | null>(null);
  const [dateDismissed, setDateDismissed] = useState(false);
  const [dateSaving, setDateSaving] = useState(false);
  const [dateError, setDateError] = useState('');
  const visitSession = useRef<ReadingSession | null>(null);
  const pausedRef = useRef(paused);
  const pauseChanged = useRef<((value: boolean) => void) | null>(null);
  useLayoutEffect(() => {
    if (pauseChanged.current) pauseChanged.current(paused);
    else pausedRef.current = paused;
  }, [paused]);
  const savedRef = useRef(onSaved); savedRef.current = onSaved;
  useEffect(() => () => {
    if (visitSession.current) void finishOwnedTimingVisit(visitSession.current).catch(failure => console.warn('Bridge visit close deferred:', failure.message));
  }, []);
  useEffect(() => {
    let disposed = false, session: ReadingSession | null = null, blocked = false, stopped = false, connected = false;
    let confirmedSeconds = 0, limitReached = false, visitLimit = WEEKLY_LIMIT;
    let verifiedSeconds = -1;
    let receiptElapsed = -1, leaseDeadline = 0, renewAt = Infinity;
    let saving: Promise<void> | null = null;
    setClosedMonth(false);
    setRunning(false);
    let lastActivity = performance.now(), lastTick = performance.now();
    let visible = !document.hidden, focused = document.hasFocus(), eligible = false, suspended = false;
    const activityId = `week:${moduleId}:${weekId}`;
    const storagePrefix = `studio:weekly-reading:v4:${kind}:${learnerId}:${activityId}`;
    const active = () => !limitReached && !stopped && !pausedRef.current && visible && focused && !suspended && performance.now()-lastActivity < 60000;
    const display = () => {
      if (!disposed && session) setSeconds(Math.min(visitLimit, confirmedSeconds + (blocked || stopped ? 0 : Math.floor(pendingOwnedTimingMilliseconds(session)/1000))));
    };
    const failed = (failure: unknown) => {
      if (disposed) return;
      if ((failure as { code?: string })?.code === 'reading_date_required') {
        stopped = true; setRunning(false); setDeclaredAt(null); setDateDismissed(false); setRetry(value => value+1); return;
      }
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
    const received = (receipt: ReadingReceipt | undefined) => {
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
        confirmedSeconds = receipt.visitSeconds ?? 0;
        const weeklyObserved = receipt.weeklyObservedSeconds ?? receipt.weeklySeconds ?? 0;
        limitReached = weeklyObserved >= WEEKLY_LIMIT;
        setWeeklyLimitReached(limitReached);
        visitLimit = Math.max(0, WEEKLY_LIMIT-weeklyObserved+confirmedSeconds);
        if (limitReached) renewAt = receivedAt+60000;
        setPendingRequired(receipt.pendingRequiredActivity === true);
        const wasEligible = eligible;
        eligible = connected && active() && performance.now() < leaseDeadline;
        if (eligible && !wasEligible) lastTick = performance.now();
        setRunning(eligible && !blocked);
        display(); setName(receipt.activityName || 'Weekly reading'); setError('');
        if (receipt.bridgeSaved) savedRef.current?.();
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
      if (checkpoint && connected && (active() || limitReached && visible && focused && !pausedRef.current) && !saving && now >= renewAt) {
        renewAt = Infinity;
        saving = save(active()).finally(() => { saving = null; });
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
      if (session && !stopped) void finishOwnedTimingVisit(session).then(received).catch(failure => {
        failed(failure);
        // Unacknowledged intervals remain available for recovery on the next visit.
        console.warn('Reading checkpoint deferred:', failure.message);
      });
    };
    const show = () => {
      if (!suspended) return;
      visitSession.current = null; setSeconds(0); setDeclaredAt(null); setDateDismissed(false); setDatePrompt(null);
      setRetry(value => value+1);
    };
    const connect = async () => {
      const endpoint = `/learner_api/studio-reading/${kind}/${encodeURIComponent(learnerId)}/`;
      const csrfResponse = await fetch(`${endpoint}?activityId=${encodeURIComponent(activityId)}`, { credentials: 'include' });
      const csrf = await csrfResponse.json();
      if (!csrfResponse.ok) throw new Error(csrf.error || 'Reading time could not connect.');
      if (disposed) return;
      setClosedDate(csrf.dateRequired === true);
      if (csrf.dateRequired && !declaredAt) {
        setError('Today is not a valid recording day. Change the recording date or page time will not be counted.');
        if (!dateDismissed) setDatePrompt(csrf);
        return;
      }
      session = visitSession.current;
      if (!session || session.activityId !== activityId || session.learnerKind !== kind || String(session.learnerId) !== learnerId
        || session.readingPolicy !== 4 || session.readingDay !== csrf.recordingDay || (session.readingRequestedAt ?? null) !== declaredAt) {
        const response = await serializeTimingRequest(kind, learnerId, () => fetch(endpoint, { method: 'POST', credentials: 'include',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf.csrfToken },
          body: JSON.stringify({ activityId, timingProtocol: 1, declaredCompletedAt: declaredAt }) }));
        const data = await response.json();
        if (!response.ok) {
          if (data.code === 'reading_date_required') { setDatePrompt(data); setDateError(data.error); return; }
          throw new Error(data.error || 'Reading time could not start.');
        }
        session = { ...data, readingRequestedAt: declaredAt };
        visitSession.current = session;
        localStorage.setItem(`${storagePrefix}:${session!.sessionId}`, JSON.stringify(session));
      }
      if (!session || session.readingPolicy !== 4 || session.timingProtocol !== 1 || session.activityId !== activityId) throw new Error('Your reading draft needs review. It has been retained.');
      const receipt = await flushOwnedTiming(session, !disposed && active());
      anchorOwnedTiming(session, receipt?.elapsedMilliseconds ?? 0);
      if (!disposed) {
        connected = true; setDatePrompt(null); setDateError('');
        received(receipt);
        lastTick = performance.now(); eligible = active() && lastTick < leaseDeadline; setRunning(eligible && !blocked);
      }
    };
    void connect().catch(failed).finally(() => { if (!disposed) setDateSaving(false); });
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
  }, [kind, learnerId, moduleId, weekId, retry, declaredAt, dateDismissed]);
  const clock = [Math.floor(seconds/3600), Math.floor(seconds/60)%60, seconds%60].map(v => String(v).padStart(2, '0')).join(':');
  const Icon = running ? Clock : Pause;
  const canChangeDate = closedDate && !declaredAt && !closedMonth;
  return <section aria-label="Page time" className="relative flex flex-wrap items-center justify-between gap-3 rounded-lg border border-primary/15 bg-sage px-4 py-3 text-foreground">
    <div className="min-w-0 flex-1 basis-full"><p className="flex items-center gap-2 text-sm font-semibold text-primary"><Icon size={16} aria-hidden="true" />Page time<span className="text-xs font-normal">{weeklyLimitReached || seconds >= WEEKLY_LIMIT ? 'Weekly limit reached' : running ? 'Running' : 'Paused'}</span></p>
      <p className="text-xs text-muted-foreground">{name}</p>
      {pendingRequired && <p className="text-xs text-muted-foreground">Pending: complete a new required activity during this visit before this time counts.</p>}
      {error && <p role="alert" className="text-xs">{error} {!closedMonth && !canChangeDate && <button onClick={() => { setDateDismissed(false); setRetry(v => v+1); }}>Retry</button>}</p>}</div>
    {datePrompt && <CompletionTimeDialog reason={datePrompt.validation?.reason ?? ''} holidayName={datePrompt.validation?.holidayName ?? ''}
      holidays={datePrompt.holidays ?? []} submitting={dateSaving}
      serverError={dateError || `${datePrompt.validation?.message ?? 'Review the recording date.'} Change the recording date or page time will not be counted.`}
      onClose={() => { setDatePrompt(null); setDeclaredAt(null); setDateDismissed(true); }}
      onSubmit={value => { setDateSaving(true); setDateError(''); setDeclaredAt(value); setRetry(v => v+1); }} />}
    <div className="flex w-full flex-wrap items-center justify-between gap-3">
      <span role="timer" aria-label="Recorded reading time" aria-live="off" title="Includes active time awaiting server verification." className="font-mono text-2xl font-semibold tabular-nums tracking-tight text-primary">{clock}</span>
      {canChangeDate && <button type="button" aria-haspopup="dialog" disabled={dateSaving}
        onClick={() => { setDateError(''); setDateDismissed(false); setRetry(v => v+1); }}
        className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-primary/25 bg-background px-3 py-2 text-sm font-semibold text-primary transition-colors hover:bg-primary/10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:opacity-50">
        <CalendarDays size={16} aria-hidden="true" />Change recording date
      </button>}
    </div>
  </section>;
}
