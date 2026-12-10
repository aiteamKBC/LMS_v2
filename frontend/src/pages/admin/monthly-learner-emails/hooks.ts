import { useCallback, useEffect, useState } from 'react';

/** Commit a typed value after a pause, so each keystroke is not a request. */
export function useDebounced<T>(value: T, delay = 350): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return settled;
}

/**
 * A page number that falls back to 1 whenever `filterKey` changes. Derived
 * rather than reset in an effect, so a filter change never fetches a stale,
 * possibly out-of-range page first.
 */
export function usePageForFilters(filterKey: string): [number, (page: number) => void] {
  const [state, setState] = useState({ key: filterKey, page: 1 });
  const page = state.key === filterKey ? state.page : 1;
  const setPage = useCallback((next: number) => setState({ key: filterKey, page: next }), [filterKey]);
  return [page, setPage];
}
