import { lazy, Suspense, type ReactElement } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Link, MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom';
import { RequireAuth } from '@/components/feature/RequireAuth';
import { OldOtjhProvider } from '@/features/old-otjh/hooks';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { calendar, lectures, monthly, week } from '../reminders/fixtures';
import StudioLayout from './StudioLayout';

const session = vi.hoisted(() => ({
  auth: { account: { id: 1, role: 'learner', subjectId: 125, learnerType: 'commercial', displayName: 'Test Learner' } },
  isInitialized: true, logout: vi.fn(),
}));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => session }));
// Eligibility is an independent prerequisite, not one of the shared page reads
// counted below. Keep the real gate and the existing navigation/read assertions.
vi.mock('@/api/learnerRead', async original => {
  const actual = await original<typeof import('@/api/learnerRead')>();
  return { ...actual, readLearnerJson: (path: string, options?: Parameters<typeof actual.readLearnerJson>[1]) =>
    path === '/learner_api/studio/commercial/125/eligibility/'
      ? Promise.resolve({ eligible: true, moduleId: 'M1' })
      : actual.readLearnerJson(path, options) };
});
const attempts: string[] = [];
let denied = false;
beforeEach(() => {
  clearAllCachedResources(); attempts.length = 0; denied = false;
  session.auth.account = { id: 1, role: 'learner', subjectId: 125, learnerType: 'commercial', displayName: 'Test Learner' };
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input), 'http://localhost').pathname;
    attempts.push(path); expect(init?.method ?? 'GET').toBe('GET');
    let data: unknown;
    if (path === '/login_api/learner-entry/') data = { classification: 'new', required: denied, canAccess: !denied };
    else if (path.endsWith('/first-session/')) data = { access: 'open' };
    else if (/\/(calendar|review-sessions)\//.test(path)) {
      const response = calendar(); response.learner = { kind: 'commercial', id: session.auth.account.subjectId }; data = response;
    } else if (path.endsWith('/lectures/')) data = lectures();
    else if (path.endsWith('/monthly/plan/')) data = monthly();
    else if (path.includes('/overview-week/')) data = week();
    else if ((path.includes('/studio/') && path.endsWith('/home/')) || path.includes('/weekly-presentation/')) data = { modules: [], weeks: [], selectedWeek: null };
    else if (path.includes('/web-points/') || path.endsWith('/points/')) data = { weeks: {} };
    else if (path.includes('/feedback-updates/')) data = { updates: [] };
    else if (path.includes('/metrics/')) data = { programme: {}, ksb: {}, otjh: {} };
    else throw new Error(`Unexpected request ${path}`);
    return new Response(JSON.stringify(data));
  }));
});
afterEach(() => { cleanup(); clearAllCachedResources(); vi.unstubAllGlobals(); vi.restoreAllMocks(); vi.useRealTimers(); });

function Page({ title }: { title: string }) {
  const navigate = useNavigate();
  return <><h1>{title}</h1><button onClick={() => navigate(-1)}>History back</button><button onClick={() => navigate(1)}>History forward</button></>;
}
function mount(delayed?: ReturnType<typeof lazy>, path = '/studio/assignments') {
  const Delayed = delayed;
  return render(<MemoryRouter initialEntries={[path]}>
    {/* Routing controls belong to this harness now that the drawer lists only module weeks. */}
    <nav aria-label="Test route navigation"><Link to="/studio">Current week</Link><Link to="/studio/assignments">Assignments</Link><Link to="/studio/reminders">Reminders</Link><Link to="/studio/calendar">Calendar</Link></nav>
    <OldOtjhProvider key={session.auth.account.id}>
    <Suspense fallback={<p>Global application skeleton</p>}><Routes><Route element={<RequireAuth />}>
      <Route path="/studio" element={<StudioLayout />}>
        <Route index element={<Page title="Home content" />} />
        <Route path="assignments" element={<Page title="Assignment content" />} />
        <Route path="calendar" element={Delayed ? <Delayed /> : <Page title="Calendar content" />} />
        <Route path="reminders" element={<Page title="Reminder content" />} />
      </Route>
    </Route></Routes></Suspense>
  </OldOtjhProvider></MemoryRouter>);
}

describe('persistent authorized Studio navigation', () => {
  it('keeps the real shell visible while a child chunk suspends and resumes it in main', async () => {
    let resolve!: (value: { default: () => ReactElement }) => void;
    const Delayed = lazy(() => new Promise<{ default: () => ReactElement }>(done => { resolve = done; }));
    mount(Delayed);
    await screen.findByRole('heading', { name: 'Assignment content' });
    const header = screen.getByRole('banner');
    const menu = screen.getByRole('button', { name: 'Open Studio navigation' });
    fireEvent.click(screen.getByRole('link', { name: 'Calendar' }));
    expect(header).toBeVisible(); expect(menu).toBeVisible();
    // React Router's transition retains already revealed content while the
    // new chunk loads; the shell and previous page remain usable.
    expect(screen.getByRole('heading', { name: 'Assignment content' })).toBeVisible();
    expect(screen.queryByText('Global application skeleton')).toBeNull();
    await act(async () => resolve({ default: () => <Page title="Calendar content" /> }));
    await screen.findByRole('heading', { name: 'Calendar content' });
    expect(screen.getByRole('banner')).toBe(header);
    expect(attempts.filter(path => path === '/login_api/learner-entry/')).toHaveLength(1);
    expect(attempts.filter(path => path.endsWith('/first-session/'))).toHaveLength(1);
  });

  it('shows a calm local loader on a direct lazy route', async () => {
    let resolve!: (value: { default: () => ReactElement }) => void;
    const Delayed = lazy(() => new Promise<{ default: () => ReactElement }>(done => { resolve = done; }));
    mount(Delayed, '/studio/calendar');
    await screen.findByText('Loading Studio content…');
    const header = screen.getByRole('banner');
    expect(header).toBeVisible();
    expect(screen.queryByText('Global application skeleton')).toBeNull();
    await act(async () => resolve({ default: () => <Page title="Calendar content" /> }));
    await screen.findByRole('heading', { name: 'Calendar content' });
    expect(screen.getByRole('banner')).toBe(header);
  });

  it('offers recovery during a long chunk wait without replacing the shell', async () => {
    vi.useFakeTimers();
    const Delayed = lazy(() => new Promise<{ default: () => ReactElement }>(() => undefined));
    mount(Delayed, '/studio/calendar');
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    expect(screen.getByText('Loading Studio content…')).toBeVisible();
    const header = screen.getByRole('banner');
    await act(async () => { await vi.advanceTimersByTimeAsync(15_000); });
    expect(screen.getByText('This page is taking longer than usual.')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Reload this page' })).toBeVisible();
    expect(header).toBeVisible();
  });

  it('does not restart shared reads on Home/Assignments transitions or Back/Forward', async () => {
    mount(undefined, '/studio/calendar');
    await screen.findByRole('heading', { name: 'Calendar content' });
    await waitFor(() => expect(attempts).toHaveLength(9));
    const header = screen.getByRole('banner');
    for (const [link, title] of [['Current week', 'Home content'], ['Assignments', 'Assignment content'], ['Reminders', 'Reminder content'], ['Calendar', 'Calendar content']]) {
      fireEvent.click(screen.getByRole('link', { name: link }));
      await screen.findByRole('heading', { name: title });
      expect(screen.getByRole('banner')).toBe(header);
    }
    fireEvent.click(screen.getByRole('button', { name: 'History back' }));
    await screen.findByRole('heading', { name: 'Reminder content' });
    fireEvent.click(screen.getByRole('button', { name: 'History forward' }));
    await screen.findByRole('heading', { name: 'Calendar content' });
    await waitFor(() => expect(attempts).toHaveLength(11));
    expect(new Set(attempts).size).toBe(11);
  });

  it('revalidates a saved record and fails closed without treating an event as authorization', async () => {
    mount(); await screen.findByRole('heading', { name: 'Assignment content' });
    denied = true;
    fireEvent(window, new Event('previous-record-updated'));
    await screen.findByRole('dialog', { name: 'Review and sign your previous learning record' });
    expect(screen.queryByRole('heading', { name: 'Assignment content' })).toBeNull();
    expect(attempts.filter(path => path === '/login_api/learner-entry/')).toHaveLength(2);
  });

  it('contains a child rendering failure inside main and recovers on another route', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const Broken = lazy(async () => ({ default: () => { throw new Error('Synthetic route failure'); } }));
    mount(Broken); await screen.findByRole('heading', { name: 'Assignment content' });
    const header = screen.getByRole('banner');
    fireEvent.click(screen.getByRole('link', { name: 'Calendar' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('This Studio page could not open');
    expect(header).toBeVisible();
    fireEvent.click(screen.getByRole('link', { name: 'Assignments' }));
    await screen.findByRole('heading', { name: 'Assignment content' });
    expect(screen.getByRole('banner')).toBe(header);
  });
});
