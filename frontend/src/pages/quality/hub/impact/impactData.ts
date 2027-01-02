import { useEffect, useState } from 'react';
import { LEARNER_SOURCE_READ_TIMEOUT_MS, readLearnerJson } from '@/api/learnerRead';
import { learningFetch } from '@/lib/personalLearning';
import { inPeriod } from '../previewData';

export const sources = ['sessions', 'history', 'feedback', 'teaching', 'calls'] as const;
export type Source = typeof sources[number];
export type Page = 'overview' | 'sessions' | 'feedback' | 'teaching' | 'calls' | 'emails';
export type Group = 'PR' | 'MCM';
type Counts = {
  total: number; base: number; positive: number;
  recorded?: number; ratedCalls?: number; answered?: number;
};
export type Bucket = Counts & { date: string; group: string };
export type Snapshot = { buckets: Bucket[]; asOf: string };
export type Results = Partial<Record<Source, Snapshot | 'failed'>>;
export const periods = { all: 'All time', month: 'This month', quarter: 'This quarter', year: 'This year' };
export const number = (n: number) => n.toLocaleString('en-GB');
export const percent = (n: number, base: number) => base ? (100 * n / base).toFixed(1) + '%' : 'Insufficient evidence';
export const checked = (value: string) => new Date(value).toLocaleString('en-GB', {
  dateStyle: 'medium', timeStyle: 'short', timeZone: 'Europe/London',
}) + ' UK';
const dayFormat = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/London' });
const dayLabel = (day: string) => new Date(day + 'T12:00:00Z').toLocaleDateString('en-GB', {
  day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Europe/London',
});

export function appliedPeriod(params: URLSearchParams, fallback = 'All time') {
  const from = params.get('from');
  const to = params.get('to');
  if (from && to) return from > to ? 'Invalid date range' : dayLabel(from) + ' – ' + dayLabel(to);
  if (from) return 'From ' + dayLabel(from);
  if (to) return 'Up to ' + dayLabel(to);
  return periods[params.get('period') || ''] || fallback;
}

export function impactLink(params: URLSearchParams, page: Page, tab?: string, form?: string) {
  const next = new URLSearchParams({ mode: 'executive', focus: 'highlights', page });
  for (const field of ['period', 'from', 'to', 'present']) {
    const value = params.get(field);
    if (value) next.set(field, value);
  }
  if (tab) next.set('tab', tab);
  if (form) next.set('form', form);
  return '?' + next;
}

export function internalLink(params: URLSearchParams) {
  const next = new URLSearchParams({ mode: 'executive', page: 'overview' });
  for (const key of ['period', 'from', 'to']) if (params.get(key)) next.set(key, params.get(key)!);
  return '?' + next;
}

export function selection(params: URLSearchParams, kind?: Group) {
  const today = dayFormat.format(new Date());
  const period = params.get('period');
  const range = new URLSearchParams(params);
  // A manual selection always takes precedence over review defaults.
  if (kind && !period && !range.has('from') && !range.has('to')) {
    const start = new Date(today.slice(0, 7) + '-01T12:00:00Z');
    if (kind === 'PR') start.setUTCMonth(start.getUTCMonth() - 2);
    range.set('from', dayFormat.format(start));
    range.set('to', today);
  }
  const label = range.has('from') || range.has('to')
    ? [range.get('from') ? dayLabel(range.get('from')!) : 'Start', range.get('to') ? dayLabel(range.get('to')!) : 'Latest'].join(' – ')
    : (periods[period || 'all'] || periods.all);
  return { range, label };
}

export function subset(data: Snapshot, params: URLSearchParams, kind?: Group, form?: string) {
  const { range } = selection(params, kind);
  return data.buckets.filter(row => (!kind || row.group === kind) && (!form || row.group === form)
    && inPeriod(row.date, range));
}

export function sum(rows: Bucket[]) {
  const total = { total: 0, positive: 0, base: 0, recorded: 0, ratedCalls: 0, answered: 0 };
  for (const row of rows) {
    for (const key of Object.keys(total)) total[key] += row[key] ?? 0;
  }
  return total;
}

export function forms(rows: Bucket[]) {
  return Array.from(new Set(rows.map(r => r.group)), group =>
    ({ group, ...sum(rows.filter(r => r.group === group)) }))
    .sort((a, b) => b.total - a.total || a.group.localeCompare(b.group, 'en-GB'));
}

export function formTitle(group: string) {
  return group.replace(/\bmcm\b/ig, 'MCM').replace('Post progress review employer', 'Post progress review · employer');
}

export function coverage(rows: Bucket[]) {
  const days = rows.map(r => r.date).filter(Boolean).sort();
  if (!days.length) return rows.length ? 'Dates unavailable' : 'No eligible records';
  return dayLabel(days[0]) + (days[0] === days.at(-1) ? '' : ' – ' + dayLabel(days.at(-1)!));
}

export function monthly(rows: Bucket[]) {
  const grouped = new Map<string, Bucket[]>();
  for (const r of rows) {
    if (!r.date) continue;
    const month = r.date.slice(0, 7);
    if (!grouped.has(month)) grouped.set(month, []);
    grouped.get(month)!.push(r);
  }
  const keys = [...grouped.keys()].sort();
  if (!keys.length) return [];
  const first = new Date(keys[0] + '-01T00:00:00Z');
  const end = new Date(keys.at(-1) + '-01T00:00:00Z');
  const points = [];
  for (const d = new Date(first); d <= end; d.setUTCMonth(d.getUTCMonth() + 1)) {
    const key = d.toISOString().slice(0, 7);
    const { base, positive } = sum(grouped.get(key) ?? []);
    points.push({
      label: d.toLocaleDateString('en-GB', { month: 'short', year: '2-digit', timeZone: 'UTC' }),
      value: base ? 100 * positive / base : null, base, positive,
    });
  }
  return points;
}

async function loadImpact(source: Source, signal: AbortSignal): Promise<Snapshot> {
  const url = '/coach_api/qms/hub/' + source + '/?focus=highlights';
  if (source !== 'sessions') return readLearnerJson<Snapshot>(url, { signal, cache: 'no-store' });
  // Booking and attendance checks across both sources can exceed the usual read timeout.
  const response = await learningFetch(url, {
    cache: 'no-store', credentials: 'include', headers: { 'X-Requested-With': 'XMLHttpRequest' },
    signal: AbortSignal.any([signal, AbortSignal.timeout(LEARNER_SOURCE_READ_TIMEOUT_MS)]),
  });
  if (!response.ok) throw new Error('Session evidence unavailable');
  return response.json();
}

export function useHighlights(enabled: boolean) {
  const [results, setResults] = useState<Results>({});
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    const { signal } = controller;
    for (const source of sources) {
      const save = (result: Snapshot | 'failed') => {
        if (!signal.aborted) setResults(prev => ({ ...prev, [source]: result }));
      };
      loadImpact(source, signal)
        .then(data => {
          if (!Array.isArray(data?.buckets) || !Number.isFinite(Date.parse(data.asOf))
            || data.buckets.some(b => typeof b.date !== 'string' || typeof b.group !== 'string'
              || [b.base, b.total, b.positive].some(v => !Number.isSafeInteger(v) || v < 0)
              || (source === 'teaching' && !Number.isSafeInteger(b.recorded))
              || (source === 'calls' && [b.recorded, b.ratedCalls, b.answered].some(v => !Number.isSafeInteger(v)))
              || b.positive > b.base)) return save('failed');
          save(data);
        }).catch(() => save('failed'));
    }
    return () => { controller.abort(); setResults({}); };
  }, [revision, enabled]);
  return { results, refresh: () => { setResults({}); setRevision(r => r + 1); } };
}
