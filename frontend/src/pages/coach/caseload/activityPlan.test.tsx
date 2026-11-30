import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CoachCaseloadContent } from './page';
import { clearDashboardLearnerPageCache } from '@/features/coach/dashboard/api/dashboardApi';
import type { PlanUpdate } from '@/features/coach/dashboard/api/activityPlanEvents';

const { get, identity } = vi.hoisted(() => ({ get: vi.fn(), identity: { email: 'coach@example.invalid' } }));
vi.mock('@/lib/sharedGetJson', () => ({ fetchSharedJsonGet: get }));
vi.mock('@/lib/coachViewAs', () => ({ withCoachViewAs: (url: string) => url }));
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ auth: { account: { email: 'coach@example.invalid' } }, isInitialized: true }) }));
vi.mock('@/hooks/useCoachIdentity', () => ({ useCoachIdentity: () => ({ email: identity.email, name: 'Coach', isInitialized: true }) }));

const row = { id: '7', name: 'Synthetic learner', initials: 'SL', programme: 'Programme', programmeStatus: 'Active',
  activities: { completed: 9, total: 9, progress: 100 },
  otjh: { completed: 12, targetToDate: 15, planned: 100, progress: 80, ragStatus: 'on-track' },
  attendance: { rate: 100 }, startDate: null, lastActivity: { date: null }, lastPr: null, lastMcm: null };
const plan = { learnerId: '7', activityPlan: { completed: 3, total: 12, percent: 25 } };
function Destination() { return <output data-testid="destination">{JSON.stringify(useLocation().state)}</output>; }
function Page() { return <MemoryRouter><CoachCaseloadContent embedded dashboard /><Destination /></MemoryRouter>; }

beforeEach(() => { get.mockReset(); identity.email = 'coach@example.invalid'; clearDashboardLearnerPageCache(); });
class FakeEvents {
  static all: FakeEvents[] = [];
  callbacks = new Map<string, (event: MessageEvent) => void>();
  closed = false;
  onerror: (() => void) | null = null;
  url: string;
  constructor(url: string) { this.url = url; FakeEvents.all.push(this); }
  addEventListener(name: string, callback: (event: MessageEvent) => void) { this.callbacks.set(name, callback); }
  close() { this.closed = true; }
  plans(rows: PlanUpdate[]) { this.callbacks.get('plans')?.({ data: JSON.stringify(rows) } as MessageEvent); }
}
beforeEach(() => { FakeEvents.all = []; vi.stubGlobal('EventSource', FakeEvents); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

describe('Dashboard plan activities versus completion records', () => {
  it('receives the distinct plan with the table, keeps records visible, and sends the same plan to View Profile', async () => {
    get.mockResolvedValueOnce({ results: [{ ...row, activities: { completed: 8, total: 8, progress: 100 },
      completedRecords: 9, activityPlan: plan.activityPlan, activityPlanState: 'ready' }] });
    render(<Page />);
    expect(await screen.findByText('9 completed records')).toBeVisible();
    expect(screen.queryByLabelText('Preparing activity plan for Synthetic learner')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Activities: 100%')).not.toBeInTheDocument();
    expect(await screen.findByLabelText('Plan activities: 25%')).toBeVisible();
    expect(screen.getByText('3 / 12 plan activities')).toBeVisible();
    expect(screen.getByText('9 completed records')).toBeVisible();
    expect(screen.getByLabelText('OTJH: 80%')).toHaveTextContent('12h / 15h');
    fireEvent.click(screen.getByRole('button', { name: 'View Profile' }));
    expect(JSON.parse(screen.getByTestId('destination').textContent || '{}').activitySnapshot)
      .toEqual({ learnerId: '7', completed: 3, total: 12, percent: 25 });
    expect(get).toHaveBeenCalledTimes(1);
  });

  it('offers an explicit retry without hiding the recorded completions or caching a failure', async () => {
    get.mockResolvedValueOnce({ results: [{ ...row, activityPlanState: 'unavailable' }] });
    render(<Page />);
    fireEvent.click(await screen.findByRole('button', { name: 'Retry activity plan for Synthetic learner' }));
    act(() => FakeEvents.all.at(-1)!.plans([{ ...plan, activityPlanState: 'ready' }]));
    expect(await screen.findByText('3 / 12 plan activities')).toBeVisible();
    expect(screen.getByText('9 completed records')).toBeVisible();
    expect(get.mock.calls.filter(([url]) => url.endsWith('/learners'))).toHaveLength(1);
    expect(FakeEvents.all.at(-1)!.url).toContain('learnerIds=7');
  });

  it.each([{ completed: 0, total: 12, percent: 0 }, { completed: 0, total: 0, percent: null }])(
    'keeps real zero/empty plans distinct from an unavailable plan: %o', async activityPlan => {
      get.mockResolvedValueOnce({ results: [{ ...row, activityPlan, activityPlanState: 'ready' }] });
      render(<Page />);
      expect(await screen.findByText(`0 / ${activityPlan.total} plan activities`)).toBeVisible();
      expect(screen.getByLabelText(`Plan activities: ${activityPlan.percent === null ? 'not available' : '0%'}`)).toBeVisible();
      expect(screen.getByText('9 completed records')).toBeVisible();
      expect(screen.queryByRole('button', { name: /Retry activity/ })).not.toBeInTheDocument();
    });

  it('reuses the successful owner-scoped plan on remount', async () => {
    get.mockResolvedValueOnce({ results: [{ ...row, activityPlan: plan.activityPlan, activityPlanState: 'ready' }] });
    const first = render(<Page />);
    expect(await screen.findByText('3 / 12 plan activities')).toBeVisible();
    first.unmount();
    render(<Page />);
    expect(await screen.findByText('3 / 12 plan activities')).toBeVisible();
    expect(get).toHaveBeenCalledTimes(1);
  });

  it('sorts by distinct plan completion, not the number of records', async () => {
    const second = { ...row, id: '8', name: 'Another learner', activities: { completed: 1, total: 9, progress: 11.11 } };
    get.mockResolvedValueOnce({ results: [{ ...row, activityPlan: plan.activityPlan },
      { ...second, activityPlan: { completed: 9, total: 12, percent: 75 } }] });
    render(<Page />);
    await screen.findByText('3 / 12 plan activities');
    await screen.findByText('9 / 12 plan activities');
    expect(get.mock.calls.filter(([url]) => url.includes('/activity-plans?'))).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: 'Sort by Activities' }));
    expect(screen.getAllByRole('row').slice(2).map(item => item.textContent?.includes('Synthetic learner'))).toEqual([true, false]);
    fireEvent.click(screen.getByRole('button', { name: 'Sort by Activities' }));
    expect(screen.getAllByRole('row').slice(2).map(item => item.textContent?.includes('Synthetic learner'))).toEqual([false, true]);
  });

  it('subscribes to missing visible plans automatically without fabricated zeros', async () => {
    get.mockResolvedValueOnce({ results: [{ ...row, activityPlan: null, activityPlanState: 'pending' }] });
    render(<Page />);
    expect(await screen.findByText('Calculating activities…')).toBeVisible();
    expect(screen.queryByRole('button', { name: /Refresh activity plan/ })).not.toBeInTheDocument();
    expect(FakeEvents.all.at(-1)!.url).toContain('learnerIds=7');
    act(() => FakeEvents.all.at(-1)!.plans([{ ...plan, activityPlanState: 'ready' }]));
    expect(screen.getByText('3 / 12 plan activities')).toBeVisible();
    expect(screen.getByText('9 completed records')).toBeVisible();
    expect(get).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('0 / 0 plan activities')).not.toBeInTheDocument();
  });

  it('keeps the last successful counts visible while a refresh is pending', async () => {
    get.mockResolvedValueOnce({ results: [{ ...row, activityPlan: plan.activityPlan,
      activityPlanState: 'updating', activityPlanCalculatedAt: '2026-11-13T12:00:00Z' }] });
    render(<Page />);
    expect(await screen.findByText('3 / 12 plan activities')).toBeVisible();
    expect(screen.getByText('Updating…')).toBeVisible();
    expect(get).toHaveBeenCalledTimes(1);
  });

  it('never polls or refetches after time passes or tab visibility changes', async () => {
    const intervals = vi.spyOn(window, 'setInterval');
    get.mockResolvedValue({ results: [{ ...row, activityPlan: plan.activityPlan, activityPlanState: 'ready' }] });
    render(<Page />);
    await screen.findByText('3 / 12 plan activities');
    vi.useFakeTimers();
    try {
      await act(async () => { await vi.advanceTimersByTimeAsync(120000); });
      await act(async () => document.dispatchEvent(new Event('visibilitychange')));
      expect(get).toHaveBeenCalledTimes(1);
      expect(intervals.mock.calls.some(([, delay]) => delay === 15000)).toBe(false);
    } finally { vi.useRealTimers(); }
  });

  it('updates only the notified learner and retains hours and other learners', async () => {
    get.mockResolvedValueOnce({ results: [{ ...row, activityPlan: plan.activityPlan, activityPlanState: 'ready' },
      { ...row, id: '8', name: 'Another learner', activityPlan: { completed: 1, total: 5, percent: 20 } }] });
    render(<Page />);
    await screen.findByText('3 / 12 plan activities');
    act(() => FakeEvents.all.at(-1)!.plans([{ ...plan, activityPlan: { completed: 4, total: 12, percent: 33.33 }, activityPlanState: 'ready' }]));
    await screen.findByText('4 / 12 plan activities');
    expect(screen.getByText('1 / 5 plan activities')).toBeVisible();
    expect(screen.getAllByLabelText('OTJH: 80%')[0]).toHaveTextContent('12h / 15h');
    expect(get).toHaveBeenCalledTimes(1);
    act(() => FakeEvents.all.at(-1)!.onerror?.());
    expect(screen.getByText('4 / 12 plan activities')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Reconnect live updates' })).toBeVisible();
  });

  it('closes the subscription and ignores an event from the previous coach', async () => {
    get.mockResolvedValueOnce({ results: [{ ...row, activityPlan: plan.activityPlan }] })
      .mockResolvedValueOnce({ results: [{ ...row, name: 'Another coach learner', activityPlan: { completed: 1, total: 5, percent: 20 } }] });
    const view = render(<Page />);
    await screen.findByText('3 / 12 plan activities');
    const previous = FakeEvents.all.at(-1)!;
    identity.email = 'another-coach@example.invalid';
    view.rerender(<Page />);
    await screen.findByText('1 / 5 plan activities');
    expect(previous.closed).toBe(true);
    act(() => previous.plans([{ ...plan, activityPlanState: 'ready' }]));
    expect(screen.queryByText('3 / 12 plan activities')).not.toBeInTheDocument();
    expect(screen.getByText('Another coach learner')).toBeVisible();
    expect(get).toHaveBeenCalledTimes(2);
  });
});
