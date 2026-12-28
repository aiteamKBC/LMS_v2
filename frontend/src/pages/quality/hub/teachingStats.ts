import { useEffect, useState } from 'react';
import { readLearnerJson } from '@/api/learnerRead';
import type { LectureReport } from './LectureChecklist';
import type { LiveData } from './liveData';

export type Lecture = LiveData['teaching'][number];

export function tutorIdentity(row: Lecture) {
  return row.tutorKey || 'name:' + (row.tutor || '').trim().replace(/\s+/g, ' ').toLowerCase();
}

export function tutorGroups(rows: Lecture[], query: string, upcoming: boolean) {
  const groups = new Map<string, Lecture[]>();
  for (const row of rows) {
    // Names without a verified account stay separate from known identities.
    const key = tutorIdentity(row);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(row);
  }
  const matches = (text: string) => text.toLowerCase().includes(query);
  const order = (a: Lecture, b: Lecture) =>
    (upcoming ? 1 : -1) * (a.date || '').localeCompare(b.date || '');
  return Array.from(groups, ([key, lectures]) => {
    const tutorMatch = lectures.some((r) => matches(r.tutor || 'Tutor not recorded'));
    const filtered = tutorMatch ? lectures : lectures.filter((r) => matches([r.title, r.programme, r.group].join(' ')));
    return { key, lectures: filtered.sort(order) };
  }).filter((g) => g.lectures.length).sort((a, b) =>
    order(a.lectures[0], b.lectures[0]) || (a.lectures[0].tutor || '').localeCompare(b.lectures[0].tutor || ''));
}

export function elapsed(seconds: number) {
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, Math.floor(seconds) % 60]
    .map(value => String(value).padStart(2, '0')).join(':');
}

type Criterion = LectureReport['criteria'][number];
export type Finding = { row: Lecture; item: Criterion };
export const held = (row: Lecture) => row.heldSeconds != null;
export const status = (row: Lecture) => {
  if (row.unified) return 'AI analysed';
  const label = row.analysisStatus || row.score;
  switch (label.toLowerCase()) {
    case 'completed': return 'Legacy analysis';
    case 'failed': return 'Analysis failed';
    case 'queued': return 'Awaiting analysis';
    case 'running': return 'Analysing';
    default: return label;
  }
};
export const analysed = (row: Lecture) => row.unified || status(row) === 'Legacy analysis';
export const percent = (count: number, total: number) =>
  total ? Math.round(1000 * count / total) / 10 + '%' : 'Unavailable';

export function useFindings(lectures: Lecture[]) {
  // Resolve only saved unified reports through the same evidence/version check as the dialog.
  const [checks, setChecks] = useState<Map<string, Criterion[] | null>>(new Map());
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const queue = lectures.filter(row => held(row) && row.unified);
    setChecks(new Map());
    async function read() {
      while (!signal.aborted && queue.length) {
        const row = queue.pop()!;
        let flags: Criterion[] | null = null;
        try {
          const report = await readLearnerJson<LectureReport>(
            '/coach_api/qms/hub/lecture/?id=' + encodeURIComponent(row.id), { signal, cache: 'no-store' });
          if (report.id === row.id && report.state === 'Completed' && report.criteria?.length) {
            flags = report.criteria.filter(item => item.rating === 'Red' || item.rating === 'Not Met');
          }
        } catch {
          if (signal.aborted) return;
          // Keep the failure visible, separate from a verified empty set of findings.
          flags = null;
        }
        if (!signal.aborted) setChecks(current => new Map(current).set(row.id, flags));
      }
    }
    for (let i = 0, n = Math.min(3, queue.length); i < n; i++) void read();
    return () => controller.abort();
  }, [lectures]);
  return checks;
}

export function summarise(rows: Lecture[], checks: Map<string, Criterion[] | null>) {
  const findings = new Map<string, Finding[]>();
  let affected = 0, pending = 0, unavailable = 0, verified = 0;
  for (const row of rows) {
    if (!row.unified) continue;
    const items = checks.get(row.id);
    if (items === undefined) { pending++; continue; }
    if (items === null) { unavailable++; continue; }
    verified++;
    if (items.length) affected++;
    for (const item of items) {
      if (!findings.has(item.id)) findings.set(item.id, []);
      findings.get(item.id)!.push({ row, item });
    }
  }
  const groups = [...findings.values()].sort((a, b) => b.length - a.length || a[0].item.title.localeCompare(b[0].item.title));
  return { groups, affected, pending, unavailable, verified };
}
export type Summary = ReturnType<typeof summarise>;

const dayLabel = new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', day: 'numeric', month: 'short' });
export function weeks(rows: Lecture[]) {
  const counts = new Map<number, { held: number; analysed: number }>();
  for (const row of rows) {
    // The API supplies UK calendar dates. Use UTC for day arithmetic across DST boundaries.
    if (!row.date) continue;
    const day = new Date(row.date + 'T00:00:00Z');
    const monday = day.setUTCDate(day.getUTCDate() - (day.getUTCDay() + 6) % 7);
    const bucket = counts.get(monday) || { held: 0, analysed: 0 };
    bucket.held++;
    if (analysed(row)) bucket.analysed++;
    counts.set(monday, bucket);
  }
  return [...counts].sort(([a], [b]) => a - b).slice(-10)
    .map(([date, count]) => ({ date, label: dayLabel.format(date), ...count }));
}
