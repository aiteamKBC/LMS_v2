import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Clock, Pause } from 'lucide-react';
import type { TimeTrackingSession } from '@/api/timeTracking';
import { anchorOwnedTiming, flushOwnedTiming, flushOwnedTimingOnUnload, observeOwnedTiming, type TimingReceipt } from '@/lib/ownedTiming';

export function StudioWeeklyReadingTimer({ kind, learnerId, moduleId, weekId, paused, onSaved }: {
  kind: string; learnerId: string; moduleId: string; weekId: string; paused: boolean; onSaved: () => void;
}) {
  const [seconds, setSeconds] = useState(0), [running, setRunning] = useState(false), [error, setError] = useState('');
  const [name, setName] = useState('Weekly reading');
  const [retry, setRetry] = useState(0);
  const pausedRef = useRef(paused);
  const pauseChanged = useRef<((value: boolean) => void) | null>(null);
  useLayoutEffect(() => {
    if (pauseChanged.current) pauseChanged.current(paused);
    else pausedRef.current = paused;
  }, [paused]);
  const savedRef = useRef(onSaved); savedRef.current = onSaved;
  useEffect(() => {
    let disposed = false, session: TimeTrackingSession | null = null, blocked = false;
    let lastActivity = performance.now(), lastTick = performance.now(), lastSave = 0;
    let visible = !document.hidden, focused = document.hasFocus(), eligible = false, suspended = false;
    const activityId = `week:${moduleId}:${weekId}`;
    const storageKey = `studio:weekly-reading:v1:${kind}:${learnerId}:${activityId}`;
    const active = () => !pausedRef.current && visible && focused && !suspended && performance.now()-lastActivity < 60000;
    const received = (receipt: TimingReceipt | undefined) => {
      if (!disposed && receipt) {
        blocked = receipt.pausedByActivity === true;
        setSeconds(receipt.weeklySeconds ?? 0); setName(receipt.activityName || 'Weekly reading'); setError('');
        savedRef.current();
      }
    };
    const save = async (enabled: boolean) => {
      if (!session) return;
      try {
        received(await flushOwnedTiming(session, enabled));
      } catch (failure) { if (!disposed) setError(failure instanceof Error ? failure.message : 'Reading time could not be saved. Your draft is kept.'); }
    };
    const tick = () => {
      const now = performance.now();
      if (session && eligible && now-lastTick <= 2000) {
        try { observeOwnedTiming(session, lastTick, now); }
        catch (failure) { setError(failure instanceof Error ? failure.message : 'Reading time could not be saved.'); }
      }
      lastTick = now;
      // Observe foreground eligibility continuously. Only the server can decide
      // when another device's activity stopped; a stale receipt must not erase
      // eligible observations after that release. Ownership still excludes them.
      eligible = !!session && active();
      if (!disposed) setRunning(eligible && !blocked);
      if (session && now-lastSave >= 10000) { lastSave = now; void save(active()); }
    };
    const interact = () => { lastActivity = performance.now(); };
    pauseChanged.current = value => {
      tick(); // Close the previous state at the transition, not the next tick.
      pausedRef.current = value;
      eligible = !!session && active();
      setRunning(eligible && !blocked);
      void save(active());
    };
    const visibility = () => { tick(); visible = !document.hidden; eligible = !!session && active(); void save(active()); };
    const blur = () => { tick(); focused = false; eligible = false; void save(false); };
    const focus = () => { focused = true; interact(); lastTick = performance.now(); eligible = !!session && active(); void save(active()); };
    const hide = () => {
      tick(); suspended = true; eligible = false;
      if (session) void flushOwnedTimingOnUnload(session).then(received).catch(failure => {
        // Unacknowledged intervals remain available for recovery on the next visit.
        console.warn('Reading checkpoint deferred:', failure.message);
      });
    };
    const show = () => { suspended = false; focus(); };
    const connect = async () => {
      const endpoint = `/learner_api/studio-reading/${kind}/${encodeURIComponent(learnerId)}/`;
      const csrfResponse = await fetch(endpoint, { credentials: 'include' });
      const csrf = await csrfResponse.json();
      if (!csrfResponse.ok) throw new Error(csrf.error || 'Reading time could not connect.');
      const stored = localStorage.getItem(storageKey);
      if (stored) session = { ...JSON.parse(stored), csrfToken: csrf.csrfToken };
      else {
        const response = await fetch(endpoint, { method: 'POST', credentials: 'include',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf.csrfToken },
          body: JSON.stringify({ activityId, timingProtocol: 1 }) });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Reading time could not start.');
        session = data;
        localStorage.setItem(storageKey, JSON.stringify(session));
      }
      if (!session || session.timingProtocol !== 1 || session.activityId !== activityId) throw new Error('Your reading draft needs review. It has been retained.');
      const receipt = await flushOwnedTiming(session, !disposed && active());
      anchorOwnedTiming(session, receipt?.elapsedMilliseconds ?? 0);
      if (!disposed) {
        blocked = receipt?.pausedByActivity === true;
        setSeconds(receipt?.weeklySeconds ?? 0); setName(receipt?.activityName || 'Weekly reading'); setError('');
        lastTick = performance.now(); eligible = active(); setRunning(eligible && !blocked);
      }
    };
    void connect().catch(failure => { if (!disposed) setError(failure.message); });
    const timer = window.setInterval(tick, 1000);
    document.addEventListener('visibilitychange', visibility);
    document.addEventListener('pointerdown', interact); document.addEventListener('keydown', interact); window.addEventListener('scroll', interact, { passive: true });
    window.addEventListener('blur', blur); window.addEventListener('focus', focus); window.addEventListener('pagehide', hide); window.addEventListener('pageshow', show);
    return () => {
      tick(); disposed = true; eligible = false;
      pauseChanged.current = null;
      if (session) void flushOwnedTiming(session, false).catch(failure => { /* Evidence remains in localStorage for retry. */ console.warn('Reading checkpoint deferred:', failure.message); });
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
      {error && <p role="alert" className="text-xs">{error} <button onClick={() => setRetry(v => v+1)}>Retry</button></p>}</div>
    <span role="timer" aria-label="Recorded reading time" aria-live="off" className="font-mono text-2xl font-semibold tabular-nums tracking-tight text-primary">{clock}</span>
  </section>;
}
