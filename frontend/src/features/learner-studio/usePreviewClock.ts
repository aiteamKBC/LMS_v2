import { useCallback, useEffect, useRef, useState } from 'react';

/** In-memory practice only. It deliberately has no API, storage or learning-record writer. */
export function usePreviewClock() {
  const [active, setActive] = useState<string | null>(null);
  const [seconds, setSeconds] = useState<Record<string, number>>({});
  const tick = useRef(0);
  const pause = useCallback(() => setActive(null), []);
  const start = useCallback((id: string) => {
    tick.current = performance.now();
    setActive(id);
  }, []);
  const toggle = useCallback((id: string) => {
    tick.current = performance.now();
    setActive(previous => previous === id ? null : id);
  }, []);
  useEffect(() => {
    if (!active) return;
    let lastInteraction = performance.now();
    const interacted = () => { lastInteraction = performance.now(); };
    const visibility = () => { if (document.hidden) pause(); };
    const timer = window.setInterval(() => {
      const now = performance.now();
      if (document.hidden || now - lastInteraction > 90_000) { pause(); return; }
      const elapsed = Math.min(2, Math.max(0, (now - tick.current) / 1000));
      tick.current = now;
      setSeconds(previous => ({ ...previous, [active]: (previous[active] || 0) + elapsed }));
    }, 1000);
    document.addEventListener('visibilitychange', visibility);
    window.addEventListener('pointerdown', interacted);
    window.addEventListener('keydown', interacted);
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange', visibility); window.removeEventListener('pointerdown', interacted); window.removeEventListener('keydown', interacted); };
  }, [active, pause]);
  return { active, seconds, start, pause, toggle };
}
