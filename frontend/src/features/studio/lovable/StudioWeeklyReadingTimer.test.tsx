import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { StudioWeeklyReadingTimer } from './StudioWeeklyReadingTimer';
import { StrictMode } from 'react';
import { AppIcon } from '@/components/feature/AppIcon';
import { pendingOwnedTimingMilliseconds } from '@/lib/ownedTiming';

let serial = 0;
let calls: { url: string; body: any }[];
let hidden = false;
let fail = false;
let blocked = false;
let closedCode = '';
let dateRequired = false, pendingRequired = false, weeklySeconds = 7;
let dateRejected = false, bridgeSaved = false;
let session: any;
const props = { kind: 'commercial', learnerId: '201', moduleId: 'M1', weekId: 'W1', paused: false, onSaved: vi.fn() };
beforeEach(() => {
  localStorage.clear(); vi.useFakeTimers(); hidden = false; fail = false; blocked = false; closedCode = ''; calls = []; dateRequired = false; dateRejected = false; pendingRequired = false; weeklySeconds = 7;
  vi.stubGlobal('AppIcon', AppIcon);
  bridgeSaved = false; props.onSaved.mockClear();
  vi.spyOn(document, 'hasFocus').mockReturnValue(true);
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden);
  session = { sessionId: `page-${++serial}`, trackingToken: 'signed', startedAt: '2026-12-14T10:00:00Z', countingMode: 'visible_page', timingProtocol: 1,
    readingDay: '2026-12-14', readingPolicy: 4, readingDeclaredAt: null, learnerKind: 'commercial', learnerId: '201', activityKind: 'weekly_reading', activityId: 'week:M1:W1', csrfToken: 'csrf' };
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    calls.push({ url, body });
    if (url.includes('/ownership/')) {
      if (fail) throw new Error('offline');
      if (closedCode) return { ok: false, json: async () => ({ code: closedCode, error: 'This monthly log is signed. No time was changed.', reportingMonth: '2026-12', recordingMonth: '2026-12' }) };
      return { ok: true, json: async () => ({ sessionId: session.sessionId, verifiedSeconds: 7, elapsedMilliseconds: Math.floor(performance.now()),
        weeklySeconds: pendingRequired ? 0 : weeklySeconds, weeklyObservedSeconds: weeklySeconds, visitSeconds: weeklySeconds, pendingRequiredActivity: pendingRequired, bridgeSaved, activityName: 'Reading of Projects, Control & Value', pausedByActivity: blocked }) };
    }
    const date = { recordingDay: '2026-12-14', dateRequired, holidays: [], validation: dateRequired ? { reason: 'holiday', holidayName: 'Selected holiday', message: 'Today is a selected holiday.' } : null };
    if (body && dateRejected) return { ok: false, json: async () => ({ ...date, code: 'reading_date_required', error: 'Choose a valid recording date.' }) };
    return { ok: true, json: async () => body ? session : { ...date, csrfToken: 'csrf', recordingMonth: '2026-12', recordingMonthStartedAt: '2026-12-01T00:00:00+00:00' } };
  }));
});
afterEach(async () => { cleanup(); await act(async () => { await Promise.resolve(); }); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
async function advance(ms: number) { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); }
const observations = () => calls.filter(c => c.url.includes('/ownership/'));
const intervals = () => observations().flatMap(c => c.body.intervals as [number, number][]);

it('refreshes activity hours only when bridge credit changes without restarting the visit', async () => {
  const view = render(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  expect(props.onSaved).not.toHaveBeenCalled();
  bridgeSaved = true;
  view.rerender(<StudioWeeklyReadingTimer {...props} paused />); await advance(0);
  expect(props.onSaved).toHaveBeenCalledTimes(1);
  bridgeSaved = false;
  view.rerender(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  expect(props.onSaved).toHaveBeenCalledTimes(1);
  expect(calls.filter(c => c.url.includes('/studio-reading/') && c.body)).toHaveLength(1);
});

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
  expect(calls.find(c => c.url.includes('/studio-reading/') && c.body)?.body).toEqual({ timingProtocol: 1, activityId: 'week:M1:W1', declaredCompletedAt: null });
  expect(screen.getByText('Reading of Projects, Control & Value')).toBeVisible();
  expect(screen.getByRole('timer')).toHaveTextContent('00:00:07');
  expect(screen.queryByText(/Maximum 15 minutes/)).toBeNull();
  expect(screen.queryByRole('button', { name: 'Change recording date' })).toBeNull();
  expect(localStorage.getItem('studio:page-time:v1:old')).toBe('999999');
  await advance(55000);
  expect(intervals().length).toBeGreaterThan(0);
  expect(observations().every(c => c.body.producer && c.body.trackingToken === 'signed')).toBe(true);
});

it('starts a fresh visit at zero after leaving and sends no time for the interrupted gap', async () => {
  const first = render(<StudioWeeklyReadingTimer {...props} />); await advance(0); await advance(5000);
  first.unmount(); await advance(0); const before = intervals().length;
  session = { ...session, sessionId: 'new-visit', trackingToken: 'new-visit-token' }; weeklySeconds = 0;
  await advance(120000);
  render(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  expect(calls.filter(c => c.url.includes('/studio-reading/') && c.body)).toHaveLength(2);
  expect(screen.getByRole('timer')).toHaveTextContent('00:00:00');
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
  render(<StudioWeeklyReadingTimer {...props} />); await advance(0); fail = true; await advance(55000);
  expect(screen.getByRole('alert')).toHaveTextContent('offline');
  const saved = Object.keys(localStorage).filter(k => k.startsWith('learner-owned-intervals:')).map(k => localStorage.getItem(k));
  expect(saved.some(value => value !== '[]')).toBe(true);
});

it('retains earlier unacknowledged evidence and starts a new date-bound session', async () => {
  const storageKey = 'studio:weekly-reading:v1:commercial:201:week:M1:W1';
  const old = { ...session, sessionId: 'earlier-day', trackingToken: 'earlier-signed', startedAt: '2026-11-12T10:00:00Z' };
  const evidenceKey = `learner-owned-intervals:v1:${old.sessionId}:prior-browser`;
  localStorage.setItem(storageKey, JSON.stringify(old)); localStorage.setItem(evidenceKey, '[[0,300000]]');
  render(<StudioWeeklyReadingTimer {...props} />); await advance(0); await advance(10000);
  expect(calls.filter(c => c.url.includes('/studio-reading/') && c.body)).toHaveLength(1);
  expect(observations().every(c => c.body.trackingToken === session.trackingToken)).toBe(true);
  expect(pendingOwnedTimingMilliseconds(old)).toBe(300000);
  expect(JSON.parse(localStorage.getItem(storageKey)!)).toEqual(old);
  expect(localStorage.getItem(evidenceKey)).toBe('[[0,300000]]');
});

it('caps the display at fifteen minutes and keeps pending time separate from credit', async () => {
  weeklySeconds = 898; pendingRequired = true;
  render(<StudioWeeklyReadingTimer {...props} />); await advance(5000);
  expect(screen.getByRole('timer')).toHaveTextContent('00:15:00');
  expect(screen.getByText(/Pending: complete a new required activity during this visit/)).toBeVisible();
  weeklySeconds = 900; await advance(55000);
  expect(screen.getByText('Weekly limit reached')).toBeVisible();
  const count = intervals().length;
  const requests = observations().length;
  pendingRequired = false; await advance(60000);
  expect(screen.queryByText(/Pending: complete/)).toBeNull();
  expect(intervals().length).toBe(count);
  expect(observations().length-requests).toBe(1);
});

it('opens the holiday popup before starting and keeps time uncounted when dismissed', async () => {
  dateRequired = true;
  render(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  expect(screen.getByRole('dialog')).toHaveTextContent('Change the recording date or page time will not be counted.');
  expect(calls.filter(c => c.body)).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' })); await advance(60000);
  expect(calls.filter(c => c.body)).toHaveLength(0);
  expect(screen.getByText('Paused')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Change recording date' })); await advance(0);
  expect(screen.getByRole('dialog')).toBeVisible();
  expect(calls.filter(c => c.body)).toHaveLength(0);
});

it('starts only after the server accepts the chosen holiday recording date', async () => {
  dateRequired = true; dateRejected = true;
  render(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  fireEvent.change(screen.getByLabelText('Completion date'), { target: { value: '2026-12-11' } });
  fireEvent.change(screen.getByLabelText('Completion time'), { target: { value: '14' } });
  fireEvent.change(screen.getByLabelText('Completion minutes'), { target: { value: '30' } });
  fireEvent.click(screen.getByRole('button', { name: 'Final Submit' })); await advance(0);
  expect(screen.getByRole('dialog')).toHaveTextContent('Choose a valid recording date.');
  expect(observations()).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' })); await advance(0);
  expect(screen.queryByRole('dialog')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Change recording date' })); await advance(0);
  fireEvent.change(screen.getByLabelText('Completion date'), { target: { value: '2026-12-11' } });
  fireEvent.change(screen.getByLabelText('Completion time'), { target: { value: '14' } });
  fireEvent.change(screen.getByLabelText('Completion minutes'), { target: { value: '30' } });
  dateRejected = false;
  fireEvent.click(screen.getByRole('button', { name: 'Final Submit' })); await advance(0);
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Change recording date' })).toBeNull();
  expect(calls.filter(c => c.url.includes('/studio-reading/') && c.body).at(-1)?.body.declaredCompletedAt).toBe('2026-12-11T14:30:00');
  expect(observations()).toHaveLength(1);
});

it.each(['month_signed', 'month_locked', 'month_finalized'])('stops all automatic saves on definitive %s and preserves unsaved time', async code => {
  const view = render(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  closedCode = code; await advance(55000);
  const count = observations().length;
  const retained = Object.fromEntries(Object.keys(localStorage).map(k => [k, localStorage.getItem(k)]));
  expect(Object.entries(retained).some(([k,v]) => k.startsWith('learner-owned-intervals:') && v !== '[]')).toBe(true);
  expect(screen.getByText('Paused')).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent('2026-12');
  expect(screen.getByRole('alert')).toHaveTextContent('automatic retries have stopped');
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
  for (const type of ['focus', 'blur', 'pageshow', 'pagehide']) act(() => window.dispatchEvent(new Event(type)));
  act(() => document.dispatchEvent(new Event('visibilitychange')));
  await advance(120000); view.unmount(); await advance(0);
  expect(observations()).toHaveLength(count);
  expect(Object.fromEntries(Object.keys(localStorage).map(k => [k, localStorage.getItem(k)]))).toEqual(retained);
});

it('retains intervals on timing_busy and recovers on the existing renewal schedule', async () => {
  render(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  vi.mocked(fetch).mockResolvedValueOnce(new Response(JSON.stringify({
    code: 'timing_busy', error: 'Another timing save is in progress. Your intervals are kept.',
  }), { status: 409 }));
  await advance(55000);
  expect(screen.getByRole('alert')).toHaveTextContent('intervals are kept');
  expect(pendingOwnedTimingMilliseconds(session)).toBe(55000);
  act(() => document.dispatchEvent(new Event('keydown')));
  await advance(15000);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByText('Running')).toBeVisible();
  expect(intervals()).toContainEqual([0, 70000]);
  expect(pendingOwnedTimingMilliseconds(session)).toBe(0);
});

it('updates the local display each second while one slow checkpoint is pending', async () => {
  render(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  const implementation = vi.mocked(fetch).getMockImplementation()!;
  let finish!: () => void;
  vi.mocked(fetch).mockImplementationOnce((...args) => {
    const response = implementation(...args);
    return new Promise(resolve => { finish = () => { void Promise.resolve(response).then(resolve); }; });
  });
  await advance(3000); expect(screen.getByRole('timer')).toHaveTextContent('00:00:10');
  await advance(1000); expect(screen.getByRole('timer')).toHaveTextContent('00:00:11');
  await advance(51000);
  expect(observations()).toHaveLength(2); // initial lease + one pending checkpoint
  act(() => document.dispatchEvent(new Event('keydown')));
  await advance(30000);
  expect(observations()).toHaveLength(2);
  expect(screen.getByText('Running')).toBeVisible();
  expect(screen.getByRole('timer')).toHaveTextContent('00:01:32');
  await act(async () => finish());
  await advance(1000);
  expect(observations()).toHaveLength(2); // no backlog released on response
});

it('does not claim Running, observe or queue heartbeats before the initial receipt', async () => {
  const implementation = vi.mocked(fetch).getMockImplementation()!;
  let finish!: () => void;
  vi.mocked(fetch).mockImplementation((...args) => {
    const response = implementation(...args);
    if (!String(args[0]).includes('/ownership/')) return response;
    return new Promise(resolve => { finish = () => { void Promise.resolve(response).then(resolve); }; });
  });
  render(<StudioWeeklyReadingTimer {...props} />); await advance(30000);
  expect(screen.getByText('Paused')).toBeVisible();
  expect(observations()).toHaveLength(1);
  expect(screen.queryByRole('alert')).toBeNull();
  await act(async () => finish()); await advance(0);
  expect(screen.getByText('Running')).toBeVisible();
  // Teardown releases the lease too; only the initial receipt was meant to stall.
  vi.mocked(fetch).mockImplementation(implementation);
});

it('does not start duplicate sessions during StrictMode effect replay', async () => {
  render(<StrictMode><StudioWeeklyReadingTimer {...props} /></StrictMode>); await advance(0);
  expect(calls.filter(c => c.url.includes('/studio-reading/') && c.body)).toHaveLength(1);
  expect(observations()).toHaveLength(1);
});

it('does not add an unmount save after the final pagehide checkpoint', async () => {
  const view = render(<StudioWeeklyReadingTimer {...props} />); await advance(0); await advance(3000);
  act(() => window.dispatchEvent(new Event('pagehide'))); await advance(0);
  const count = observations().length;
  view.unmount(); await advance(0);
  expect(observations()).toHaveLength(count);
});


it('renews at 55-second intervals for five minutes without a request per tick', async () => {
  render(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  for (let i=0;i<30;i++) {
    act(() => document.dispatchEvent(new Event('keydown'))); await advance(10000);
  }
  expect(observations()).toHaveLength(6); // acquire once, then 55/110/165/220/275 seconds
  expect(screen.getByText('Running')).toBeVisible();
});

it('stops observations at real lease expiry while an excessively slow renewal is pending', async () => {
  render(<StudioWeeklyReadingTimer {...props} />); await advance(0);
  let finish!: () => void;
  const implementation = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementationOnce((...args) => {
    const response = implementation(...args);
    return new Promise(resolve => { finish = () => { void Promise.resolve(response).then(resolve); }; });
  });
  for (let i=0;i<10;i++) {
    act(() => document.dispatchEvent(new Event('keydown'))); await advance(10000);
  }
  expect(observations()).toHaveLength(2);
  expect(screen.getByText('Paused')).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent('lease has expired');
  expect(screen.getByRole('timer')).toHaveTextContent('00:01:37'); // seven saved plus ninety eligible
  await act(async () => finish()); await advance(0);
});
