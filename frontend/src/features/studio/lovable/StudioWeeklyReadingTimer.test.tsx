import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { StudioWeeklyReadingTimer } from './StudioWeeklyReadingTimer';

let serial = 0;
let calls: { url: string; body: any }[];
let hidden = false;
let fail = false;
let blocked = false;
let session: any;
const props = { kind: 'commercial', learnerId: '201', moduleId: 'M1', weekId: 'W1', paused: false, onSaved: vi.fn() };
beforeEach(() => {
  localStorage.clear(); vi.useFakeTimers(); hidden = false; fail = false; blocked = false; calls = [];
  vi.spyOn(document, 'hasFocus').mockReturnValue(true);
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden);
  session = { sessionId: `page-${++serial}`, trackingToken: 'signed', startedAt: '2026-12-14T10:00:00Z', countingMode: 'visible_page', timingProtocol: 1,
    learnerKind: 'commercial', learnerId: '201', activityKind: 'weekly_reading', activityId: 'week:M1:W1', csrfToken: 'csrf' };
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    calls.push({ url, body });
    if (url.includes('/ownership/')) {
      if (fail) throw new Error('offline');
      return { ok: true, json: async () => ({ sessionId: session.sessionId, verifiedSeconds: 7, elapsedMilliseconds: Math.floor(performance.now()),
        weeklySeconds: 7, activityName: 'Reading of Projects, Control & Value', pausedByActivity: blocked }) };
    }
    return { ok: true, json: async () => body ? session : { csrfToken: 'csrf' } };
  }));
});
afterEach(async () => { cleanup(); await act(async () => { await Promise.resolve(); }); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
async function advance(ms: number) { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); }
const observations = () => calls.filter(c => c.url.includes('/ownership/'));
const intervals = () => observations().flatMap(c => c.body.intervals as [number, number][]);

it('observes the full eligible time across immediate local activity transitions', async () => {
  const view = render(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  await advance(10500);
  view.rerender(<StudioWeeklyReadingTimer {...props} paused />); await advance(0);
  blocked = true; await advance(20000);
  blocked = false;
  view.rerender(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  await advance(4500);
  act(() => window.dispatchEvent(new Event('pagehide'))); await advance(0);
  const spans = intervals().sort(([a], [b]) => a-b);
  let end = -Infinity, total = 0;
  for (const [a,b] of spans) { total += Math.max(0, b-Math.max(a,end)); end = Math.max(end,b); }
  expect(total).toBe(15000);
  expect(spans.every(([a,b]) => b <= 10500 || a >= 30500)).toBe(true);
});

it('observes ninety seconds of reading around a thirty-second independently tracked activity', async () => {
  const view = render(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  // Study input keeps the session active without changing the timer clock.
  for (let i=0; i<6; i++) { act(() => document.dispatchEvent(new Event('keydown'))); await advance(10000); }
  view.rerender(<StudioWeeklyReadingTimer {...props} paused />); await advance(0);
  blocked = true; await advance(30000);
  blocked = false; act(() => document.dispatchEvent(new Event('keydown')));
  view.rerender(<StudioWeeklyReadingTimer {...props} />); await advance(0); await advance(30000);
  act(() => window.dispatchEvent(new Event('pagehide'))); await advance(0);
  const spans = intervals().sort(([a], [b]) => a-b);
  let end = -Infinity, total = 0;
  for (const [a,b] of spans) { total += Math.max(0, b-Math.max(a,end)); end = Math.max(end,b); }
  expect(total).toBe(90000);
  expect(spans.every(([a,b]) => b <= 60000 || a >= 90000)).toBe(true);
});

it('starts the logical week activity and shows canonical saved time without importing the old display timer', async () => {
  localStorage.setItem('studio:page-time:v1:old', '999999');
  render(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  expect(calls.find(c => c.url.includes('/studio-reading/') && c.body)?.body).toEqual({ timingProtocol: 1, activityId: 'week:M1:W1' });
  expect(screen.getByText('Reading of Projects, Control & Value')).toBeVisible();
  expect(screen.getByRole('timer')).toHaveTextContent('00:00:07');
  expect(localStorage.getItem('studio:page-time:v1:old')).toBe('999999');
  await advance(10000);
  expect(intervals().length).toBeGreaterThan(0);
  expect(observations().every(c => c.body.producer && c.body.trackingToken === 'signed')).toBe(true);
});

it('preserves the signed session across refresh and sends no time for the interrupted gap', async () => {
  const first = render(<StudioWeeklyReadingTimer {...props} />); await advance(0); await advance(5000);
  first.unmount(); await advance(0); const before = intervals().length;
  await advance(120000);
  render(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  expect(calls.filter(c => c.url.includes('/studio-reading/') && c.body)).toHaveLength(1);
  expect(intervals().length).toBe(before);
  await advance(5000); act(() => window.dispatchEvent(new Event('pagehide'))); await advance(0);
  expect(intervals().every(([a,b]) => b-a <= 10000)).toBe(true);
});

it('pauses for hidden pages, another activity, inactivity and a remote activity receipt', async () => {
  const view = render(<StudioWeeklyReadingTimer {...props} />); await advance(0); await advance(3000);
  hidden = true; act(() => document.dispatchEvent(new Event('visibilitychange'))); await advance(0);
  const prior = intervals().length; await advance(20000);
  expect(intervals().length).toBe(prior);
  hidden = false; act(() => document.dispatchEvent(new Event('visibilitychange')));
  view.rerender(<StudioWeeklyReadingTimer {...props} paused />); await advance(10000);
  expect(screen.getByText('Paused')).toBeVisible();
  blocked = true; view.rerender(<StudioWeeklyReadingTimer {...props} />); await advance(20000);
  expect(screen.getByText('Paused')).toBeVisible();
  blocked = false; await advance(70000);
  expect(screen.getByText('Paused')).toBeVisible();
});

it('keeps unacknowledged evidence and displays interrupted-save errors', async () => {
  render(<StudioWeeklyReadingTimer {...props} />); await advance(0); fail = true; await advance(10000);
  expect(screen.getByRole('alert')).toHaveTextContent('offline');
  const saved = Object.keys(localStorage).filter(k => k.startsWith('learner-owned-intervals:')).map(k => localStorage.getItem(k));
  expect(saved.some(value => value !== '[]')).toBe(true);
});
