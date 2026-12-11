import { useEffect, useState, type RefObject } from 'react';
import { Clock, Pause } from 'lucide-react';

/** Display time only: never starts an activity session or contributes learning hours. */
export function StudioPageTimer({ memory, scope, paused, accountId }: {
  memory: RefObject<Map<string, number>>; scope: string; paused: boolean; accountId?: string | number;
}) {
  const storageKey = accountId == null ? null : `studio:page-time:v1:${JSON.stringify([String(accountId), scope])}`;
  const memoryKey = storageKey ?? scope;
  const [elapsed, setElapsed] = useState(() => memory.current.get(memoryKey) ?? 0);
  const [running, setRunning] = useState(false);
  const [storageUnavailable, setStorageUnavailable] = useState(false);

  useEffect(() => {
    let total = memory.current.get(memoryKey) ?? 0;
    setStorageUnavailable(false);
    if (storageKey) {
      try {
        const saved = Number(window.localStorage.getItem(storageKey));
        if (Number.isFinite(saved) && saved >= 0) total = Math.max(total, saved);
      } catch {
        setStorageUnavailable(true);
      }
    }
    let started: number | null = null;
    let pageHidden = false;
    const checkpoint = () => {
      if (started !== null) {
        const now = performance.now();
        total += Math.max(0, now - started);
        started = now;
        memory.current.set(memoryKey, total);
        if (storageKey) {
          try {
            window.localStorage.setItem(storageKey, String(total));
            setStorageUnavailable(false);
          } catch {
            // Keep the live clock usable without claiming refresh persistence.
            setStorageUnavailable(true);
          }
        }
      }
    };
    const sync = () => {
      checkpoint();
      const active = !paused && !document.hidden && !pageHidden;
      started = active ? performance.now() : null;
      setRunning(active);
      setElapsed(total);
    };
    const hide = () => { pageHidden = true; sync(); };
    const show = () => { pageHidden = false; sync(); };
    sync();
    const interval = window.setInterval(() => { checkpoint(); setElapsed(total); }, 1000);
    document.addEventListener('visibilitychange', sync);
    window.addEventListener('pagehide', hide);
    window.addEventListener('pageshow', show);
    return () => {
      checkpoint();
      window.clearInterval(interval);
      document.removeEventListener('visibilitychange', sync);
      window.removeEventListener('pagehide', hide);
      window.removeEventListener('pageshow', show);
    };
  }, [memory, memoryKey, storageKey, paused]);

  const seconds = Math.floor(elapsed / 1000);
  const clock = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map(value => String(value).padStart(2, '0')).join(':');
  const Icon = running ? Clock : Pause;
  return <section aria-label="Page time" className="relative flex flex-wrap items-center justify-between gap-3 rounded-lg border border-primary/15 bg-sage px-4 py-3 text-foreground">
    <div><p className="flex items-center gap-2 text-sm font-semibold text-primary"><Icon size={16} aria-hidden="true" />Page time<span className="text-xs font-normal">{running ? 'Running' : 'Paused'}</span></p>
      {storageUnavailable && <p role="status" className="mt-1 text-xs text-muted-foreground">Page time could not be saved on this device.</p>}</div>
    <span role="timer" aria-label="Time on this page" aria-live="off" className="font-mono text-2xl font-semibold tabular-nums tracking-tight text-primary">{clock}</span>
  </section>;
}
