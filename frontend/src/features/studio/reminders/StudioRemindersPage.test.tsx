import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { invalidateLearnerReads } from '@/api/learnerRead';
import { StudioRemindersProvider } from './StudioRemindersProvider';
import StudioRemindersPage from './StudioRemindersPage';
import { StudioReminderBell, StudioReminderSummary } from './StudioReminderSummary';
import { useStudioReminders } from './context';
import { now, calendar, lectures, monthly, week } from './fixtures';
import { StudioCoachingProvider } from '../coaching/StudioCoachingProvider';
import { StudioCoachingSection } from '../coaching/StudioCoachingSection';

const auth = vi.hoisted(() => ({ account: { id: 1, role: 'learner', subjectId: 125, learnerType: 'commercial' } as Record<string, unknown> }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth }) }));
const requests: string[] = [];
let denied = '';
let wrongOwner = false;
let empty = false;
let updates: unknown[] = [];
const metric = { completed: 1, total: 2, percent: 50, status: 'ready' };
beforeEach(() => {
  clearAllCachedResources(); requests.length = 0; localStorage.clear(); denied = ''; wrongOwner = false; empty = false; updates = [];
  auth.account = { id: 1, role: 'learner', subjectId: 125, learnerType: 'commercial' };
  vi.spyOn(Date, 'now').mockReturnValue(now);
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost'); requests.push(url.pathname + url.search);
    expect(init?.method ?? 'GET').toBe('GET');
    if (denied && url.pathname.includes(denied)) return new Response('{"error":"Forbidden"}', { status: 403 });
    let body: unknown;
    if (url.pathname.includes('/calendar/')) { const data = calendar(); const [, kind, id] = url.pathname.match(/\/(commercial|apprenticeship)\/(\d+)/) ?? []; data.learner = { kind: kind as 'commercial' | 'apprenticeship', id: wrongOwner ? 999 : Number(id) }; if (empty) data.events = []; body = data; }
    else if (url.pathname.includes('/review-sessions/')) { const data = calendar(); data.events = data.events.map(event => ({ ...event, source: 'progress-review', id: `pr-${event.id}`, eventKey: `pr-${event.eventKey}`, title: 'Progress Review' })); body = data; }
    else if (url.pathname.includes('/lectures/')) { const data = lectures(); if (empty) data.lectures = []; body = data; }
    else if (url.pathname.includes('/monthly/plan/')) { const data = monthly(); if (empty) Object.assign(data.summary, { requiredHours: '— hrs', achievedHours: '— hrs', difference: '— hrs', differenceDirection: 'equal' }); body = data; }
    else if (url.pathname.includes('/overview-week/')) { const data = week(); if (empty) data.deadlines = []; body = data; }
    else if (url.pathname.includes('/feedback-updates/')) body = { updates };
    else if (url.pathname.includes('/metrics/')) body = { programme: metric, ksb: metric, otjh: { actual: 6, planned: 100, targetToDate: 10 } };
    else throw new Error(`Unapproved request ${url.pathname}`);
    return new Response(JSON.stringify(body));
  }));
});
afterEach(() => { cleanup(); clearAllCachedResources(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
function Surface() { return <StudioRemindersProvider><StudioReminderBell /><StudioReminderSummary /><StudioRemindersPage /></StudioRemindersProvider>; }
function view(path = '/studio/reminders') { return render(<MemoryRouter initialEntries={[path]}><Routes><Route path="/studio/reminders" element={<Surface />} /><Route path="/studio/:kind/:learnerId/reminders" element={<Surface />} /></Routes></MemoryRouter>); }

describe('Smart Reminders in-app integration', () => {
  it('loads deferred notifications and coaching together from Assignments without duplicate reads', async () => {
    render(<MemoryRouter initialEntries={['/studio/assignments']}><StudioCoachingProvider><StudioRemindersProvider><StudioReminderBell /></StudioRemindersProvider></StudioCoachingProvider></MemoryRouter>);
    expect(requests).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: /Notifications/ }));
    const panel = screen.getByRole('dialog', { name: 'Notifications' });
    await within(panel).findByRole('heading', { name: 'Monthly OTJH below target' });
    await waitFor(() => expect(within(panel).queryByText('Loading your notifications…')).toBeNull());
    expect(requests).toHaveLength(7); expect(new Set(requests).size).toBe(7);
    expect(within(panel).getAllByRole('heading', { name: 'Progress Review' })).toHaveLength(2);
    fireEvent.click(within(panel).getByRole('button', { name: 'Mark reminders as read' }));
    expect(screen.getByRole('button', { name: 'Notifications' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Close Notifications' }));
    fireEvent.click(screen.getByRole('button', { name: 'Notifications' }));
    expect(requests).toHaveLength(7);
  });
  it('shares coaching reads and canonical modal actions with Home, including BR', async () => {
    render(<MemoryRouter initialEntries={['/studio/reminders']}><StudioCoachingProvider><StudioCoachingSection /><Surface /></StudioCoachingProvider></MemoryRouter>);
    await screen.findByRole('heading', { name: 'Monthly OTJH below target' });
    await waitFor(() => expect(screen.queryByText('Loading your reminders…')).not.toBeInTheDocument());
    expect(requests.filter(path => path === '/learner_api/calendar/commercial/125/')).toHaveLength(1);
    expect(requests.filter(path => path.startsWith('/learner_api/review-sessions/'))).toHaveLength(1);
    const list = screen.getByRole('region', { name: 'Smart reminder list' });
    // Both upcoming bookings now retain Join and offer Reschedule, alongside
    // the two existing missed-meeting recovery actions (MCM and PR).
    expect(within(list).getAllByRole('button', { name: 'Reschedule' })).toHaveLength(4);
    expect(within(list).getAllByRole('link', { name: 'Join Meeting' })).toHaveLength(2);
    expect(within(list).getAllByRole('heading', { name: 'Progress Review' })).toHaveLength(2);
    expect(within(list).queryByRole('link', { name: 'Reschedule' })).not.toBeInTheDocument();
  });
  it.each(['/studio', '/studio/', '/studio/my-learning', '/studio/my-learning/', '/studio/assignments', '/studio/assignments/', '/studio/assignments/CURRENT'])('defers optional sources and starts them when the bell opens: %s', path => {
    render(<MemoryRouter initialEntries={[path]}><StudioRemindersProvider><StudioReminderBell /><StudioReminderSummary /></StudioRemindersProvider></MemoryRouter>);
    expect(requests).toHaveLength(0);
    expect(screen.getByRole('button', { name: 'Notifications' })).toHaveAttribute('aria-busy', 'true');
    expect(screen.queryByText('No action required in your supported reminders')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Notifications' }));
    expect(requests).toHaveLength(6);
  });
  it('releases Home sources once, including when primary data settles with an error', async () => {
    function Settled() {
      const data = useStudioReminders();
      return <button onClick={data?.requestLoad}>Primary reads settled</button>;
    }
    render(<MemoryRouter initialEntries={['/studio']}><StudioRemindersProvider><Settled /><StudioReminderSummary /></StudioRemindersProvider></MemoryRouter>);
    expect(requests).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: 'Primary reads settled' }));
    await screen.findByText('3 items need your attention');
    fireEvent.click(screen.getByRole('button', { name: 'Primary reads settled' }));
    expect(requests).toHaveLength(6);
  });
  it('does not carry a previous account\'s Home activation into a staff preview', async () => {
    function Settled() { return <button onClick={useStudioReminders()?.requestLoad}>Load</button>; }
    auth.account = { id: 1, role: 'staff' };
    const rendered = render(<MemoryRouter initialEntries={['/studio/commercial/125']}><Routes><Route path="/studio/:kind/:learnerId" element={<StudioRemindersProvider><Settled /><StudioReminderBell /></StudioRemindersProvider>} /></Routes></MemoryRouter>);
    expect(requests).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: 'Load' }));
    await waitFor(() => expect(requests).toHaveLength(6));
    requests.length = 0;
    auth.account = { id: 2, role: 'staff' };
    rendered.rerender(<MemoryRouter initialEntries={['/studio/commercial/125']}><Routes><Route path="/studio/:kind/:learnerId" element={<StudioRemindersProvider><Settled /><StudioReminderBell /></StudioRemindersProvider>} /></Routes></MemoryRouter>);
    expect(requests).toHaveLength(0);
    expect(screen.getByRole('button', { name: /Notifications/ })).toHaveAttribute('aria-busy', 'true');
    expect(localStorage.length).toBe(0);
  });
  it('loads the notification bell when entering another Studio page directly', async () => {
    render(<MemoryRouter initialEntries={['/studio/learning-record']}><StudioRemindersProvider><StudioReminderBell /></StudioRemindersProvider></MemoryRouter>);
    expect(await screen.findByRole('button', { name: 'Notifications, 6 unread' })).toBeVisible();
    expect(requests).toHaveLength(6);
  });
  it('shares one request per canonical source across bell, page and compact Home summary', async () => {
    view(); await screen.findByRole('heading', { name: 'Monthly OTJH below target' });
    await waitFor(() => expect(screen.queryByText('Loading your reminders…')).not.toBeInTheDocument());
    expect(requests).toHaveLength(6); expect(new Set(requests).size).toBe(6);
    expect(reminderDestination()).toBe('/studio/reminders');
    const summary = screen.getByRole('region', { name: 'Smart Reminders summary' });
    expect(within(summary).getByText('3 items need your attention')).toBeVisible();
    expect(within(summary).queryByText('November coaching')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Reschedule' })).toHaveAttribute('href', '/studio/calendar?event=mcr%3A2&date=2026-11-08');
    expect(screen.getByRole('link', { name: 'View OTJH progress' })).toHaveAttribute('href', '/studio/learning-record?view=hours');
    expect(screen.getByRole('link', { name: 'View hours' })).toHaveAttribute('href', '/studio/learning-record?view=hours');
    expect(screen.getByRole('link', { name: 'Continue learning' })).toHaveAttribute('href', '/studio');
  });
  it('filters locally without new reads and keeps canonical date/time and action navigation', async () => {
    view(); await screen.findByRole('heading', { name: 'Campaign assignment' });
    fireEvent.change(screen.getByLabelText('Category'), { target: { value: 'coaching' } });
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'missed' } });
    expect(screen.getByRole('heading', { name: 'November coaching' })).toBeVisible(); expect(screen.queryByRole('heading', { name: 'December coaching' })).not.toBeInTheDocument();
    expect(requests).toHaveLength(6);
    fireEvent.change(screen.getByLabelText('Category'), { target: { value: 'deadlines' } });
    expect(screen.getByText('No reminders match these filters')).toBeVisible();
  });
  it.each(['admin', 'staff'])('keeps %s preview read-only with no join, rebooking or read-state mutations', async role => {
    auth.account = { id: 2, role, subjectId: 9 }; view('/studio/apprenticeship/126/reminders');
    await screen.findByRole('heading', { name: 'November coaching' });
    expect(requests.every(path => path.includes('/apprenticeship/126/'))).toBe(true);
    expect(screen.queryByRole('link', { name: 'Join meeting' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Reschedule meeting in Calendar' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Mark reminders as read' })).not.toBeInTheDocument();
    expect(localStorage.length).toBe(0);
    expect(reminderDestination()).toBe('/studio/apprenticeship/126/reminders');
  });
  it('ignores another learner identity supplied in the route', async () => {
    view('/studio/apprenticeship/126/reminders'); await screen.findByRole('heading', { name: 'Campaign assignment' });
    expect(requests.every(path => path.includes('/commercial/125/'))).toBe(true);
    expect(reminderDestination()).toBe('/studio/reminders');
  });
  it('hides calendar rows when the response belongs to another learner', async () => {
    wrongOwner = true; view(); await screen.findByText('Coaching meetings could not be loaded.');
    expect(screen.queryByRole('heading', { name: 'November coaching' })).not.toBeInTheDocument();
    expect(await screen.findByRole('heading', { name: 'Campaign workshop' })).toBeVisible();
  });
  it('shows source failures without treating missing data as empty or retaining unauthorized rows', async () => {
    const node = view(); await screen.findByRole('heading', { name: 'November coaching' });
    denied = '/calendar/'; invalidateLearnerReads(); node.rerender(<MemoryRouter><Surface /></MemoryRouter>);
    // The request invalidation supersedes the existing response; no stale coaching rows survive an error.
    await screen.findByText('Coaching meetings could not be loaded.');
    expect(screen.queryByRole('heading', { name: 'November coaching' })).not.toBeInTheDocument();
  });
  it('keeps read state on the existing account/learner device key and isolates a new account', async () => {
    const node = view(); await screen.findByRole('button', { name: 'Notifications, 6 unread' });
    await waitFor(() => expect(screen.getByRole('button', { name: 'Mark reminders as read' })).not.toBeDisabled());
    fireEvent.click(screen.getByRole('button', { name: 'Mark reminders as read' }));
    expect(screen.getByRole('button', { name: 'Notifications' })).toBeVisible();
    expect(JSON.parse(localStorage.getItem('student-home-notifications:1:commercial:125') || '[]')).toHaveLength(6);
    auth.account = { id: 3, role: 'learner', subjectId: 126, learnerType: 'apprenticeship' };
    node.rerender(<MemoryRouter initialEntries={['/studio/reminders']}><Surface /></MemoryRouter>);
    expect(await screen.findByRole('button', { name: 'Notifications, 6 unread' })).toBeVisible();
    expect(localStorage.getItem('student-home-notifications:3:apprenticeship:126')).toBeNull();
  });
  it('counts a coach feedback edit as unread, links to it, and becomes unread again after a second edit', async () => {
    const update = { id: 'S1', activityType: 'assignment', activityId: 'A 1', title: 'Stakeholder report', updatedAt: '2026-12-07T09:30:00+00:00' };
    updates = [update];
    const node = view(); await screen.findByRole('button', { name: 'Notifications, 7 unread' });
    const row = screen.getByRole('heading', { name: 'Stakeholder report' }).closest('li')!;
    expect(within(row).getByText('Your coach updated the feedback on this assignment.')).toBeVisible();
    expect(within(row).getByRole('link', { name: 'View feedback' })).toHaveAttribute('href', '/learner/monthly-submission/commercial/125?assignment=A%201');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Mark reminders as read' })).not.toBeDisabled());
    fireEvent.click(screen.getByRole('button', { name: 'Mark reminders as read' }));
    expect(screen.getByRole('button', { name: 'Notifications' })).toBeVisible();
    node.unmount(); clearAllCachedResources();
    updates = [{ ...update, updatedAt: '2026-12-07T09:30:20+00:00' }];
    view(); expect(await screen.findByRole('button', { name: 'Notifications, 1 unread' })).toBeVisible();
  });
  it('does not make requests for an unauthorized role', () => {
    auth.account = { id: 9, role: 'employer' }; view();
    expect(screen.getByRole('alert')).toHaveTextContent('A verified learner'); expect(requests).toEqual([]);
  });
  it('supports an honest empty state with no fabricated dates or reminders', async () => {
    empty = true; view(); expect(await screen.findByText('No reminders to show')).toBeVisible();
    expect(screen.queryByRole('heading', { name: 'Monthly OTJH below target' })).not.toBeInTheDocument();
  });
});

function reminderDestination() {
  fireEvent.click(screen.getByRole('button', { name: /Notifications/ }));
  const href = screen.getByRole('link', { name: 'View all reminders' }).getAttribute('href');
  fireEvent.click(screen.getByRole('button', { name: 'Close Notifications' }));
  return href;
}
