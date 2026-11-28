import { useEffect, useSyncExternalStore } from 'react';
import { fetchCountryCalendars, type CalendarCountry, type CountryCalendarStatus } from '@/lib/curriculumApi';

type ReferenceState = {
  countries: CalendarCountry[];
  calendars: CountryCalendarStatus[];
  loading: boolean;
  error: string;
};
const EMPTY: ReferenceState = { countries: [], calendars: [], loading: true, error: '' };
const MAX_AGE_MS = 60_000;
let state = EMPTY;
let expiresAt = 0;
let pending: Promise<void> | null = null;
const listeners = new Set<() => void>();
const snapshot = () => state;
const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };
function publish(next: ReferenceState) {
  state = next;
  listeners.forEach(listener => listener());
}

/** One bounded, in-memory reference shared by the editor and status panel. */
export function reloadCalendarCountries(): Promise<void> {
  if (pending) return pending;
  publish({ ...state, loading: true, error: '' });
  pending = (async () => {
    try {
      const result = await fetchCountryCalendars();
      if (!Array.isArray(result.countries) || !result.countries.length
        || result.countries.some(country => !country.code || !country.label || !Array.isArray(country.weekendDays))) {
        throw new Error('The delivery calendar country reference is unavailable.');
      }
      publish({ ...result, loading: false, error: '' });
    } catch (reason) {
      publish({ countries: [], calendars: [], loading: false,
        error: reason instanceof Error ? reason.message : 'Could not load delivery calendar countries.' });
    } finally {
      expiresAt = Date.now() + MAX_AGE_MS;
      pending = null;
    }
  })();
  return pending;
}

export function useCalendarCountries(enabled = true) {
  const current = useSyncExternalStore(subscribe, snapshot, () => EMPTY);
  useEffect(() => {
    if (!enabled) return;
    const refreshIfStale = () => { if (Date.now() >= expiresAt) void reloadCalendarCountries(); };
    refreshIfStale();
    window.addEventListener('focus', refreshIfStale);
    return () => window.removeEventListener('focus', refreshIfStale);
  }, [enabled]);
  return { ...current, reload: reloadCalendarCountries };
}
