import { useCallback, useEffect, useRef, useState } from 'react';

type Result<T> = { key: string; data?: T; error?: string; loadedAt: number };

/** Scoped to one mounted account. Keep recent reads across Back, never cache errors. */
export function useFeedbackTabResource<T>(load: () => Promise<T>, enabled: boolean, revision: number, scope = '') {
  const [retry, setRetry] = useState(0);
  const key = JSON.stringify([revision, retry, scope]);
  const [result, setResult] = useState<Result<T>>();
  const cache = useRef(new Map<string, Result<T>>());
  const pending = useRef(new Map<string, Promise<T>>());
  const current = result?.key === key ? result : cache.current.get(key);
  useEffect(() => {
    if (!enabled) return;
    const cached = cache.current.get(key);
    if (cached && Date.now() - cached.loadedAt < 30000) {
      setResult(cached);
      return;
    }
    let active = true;
    const request = pending.current.get(key) ?? load();
    pending.current.set(key, request);
    request.then(data => {
      const value = { key, data, loadedAt: Date.now() };
      cache.current.set(key, value);
      if (cache.current.size > 6) cache.current.delete(cache.current.keys().next().value!);
      if (active) setResult(value);
    }).catch(reason => {
      cache.current.delete(key);
      if (active) setResult({ key, loadedAt: 0, error: reason instanceof Error ? reason.message : 'Could not load feedback.' });
    }).finally(() => { pending.current.delete(key); });
    return () => { active = false; };
  }, [load, enabled, key]);
  return {
    data: current?.data,
    loadedAt: current?.loadedAt,
    error: current?.error,
    loading: enabled && !current,
    reload: useCallback(() => setRetry(value => value + 1), []),
  };
}
