import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { readLearnerJson } from '@/api/learnerRead';
import type { CanonicalWeek, WeeklyLearningResponse } from '@/api/weeklyLearning';
import { fetchStudioHome, studioHomeResource } from '../home/studioHomeRead';
import { useWeeklyLearning } from '@/hooks/useWeeklyLearning';
import { StudioWeekMenu } from './StudioWeekMenu';

const identity = vi.hoisted(() => ({ kind: 'commercial' as const, id: '125' }));
let opened: WeeklyLearningResponse;
vi.mock('./context', () => ({ useReferenceStudio: () => ({ identity, weekly: { real: opened },
  navigation: useWeeklyLearning(identity.kind, identity.id, true, null, true, true, true, studioHomeResource),
}) }));
vi.mock('@/api/learnerRead', async original => ({
  ...await original<typeof import('@/api/learnerRead')>(), readLearnerJson: vi.fn(),
}));
function week(moduleId: string, slotNumber = 1): CanonicalWeek {
  return { id: `${moduleId}:${slotNumber}`, moduleId, weekId: `W-${moduleId}-${slotNumber}`, weekNumber: slotNumber, slotNumber,
    title: `${moduleId} learning week ${slotNumber}`, kind: 'live-session', startDate: '2026-12-07', endDate: '2026-12-13',
    status: 'current', progress: 20, completedActivities: 1, totalActivities: 5, attendance: 'upcoming', sessionState: 'upcoming', holidayNote: '', holidays: [] };
}
function plan(moduleId: string): WeeklyLearningResponse {
  return { modules: [{ id: 'CURRENT', title: 'Current planned module' }, { id: 'HISTORY', title: 'Historical module' }, { id: 'FUTURE', title: 'Future module' }],
    weeks: moduleId === 'CURRENT' ? [week('CURRENT'), week('CURRENT', 2)] : [week(moduleId)],
    selectedWeek: { weekId: `${moduleId}:1`, summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 0, plannedOtjhHours: 1, untimedActivities: 0 }, liveSession: null, activities: [] } };
}
const historical = plan('HISTORY');
const close = vi.fn();
function Location() { return <output aria-label="Location">{useLocation().pathname}</output>; }
function view() { return render(<MemoryRouter initialEntries={['/studio/week/HISTORY/slot%3AHISTORY%3A1']}><StudioWeekMenu onClose={close} /><Location /></MemoryRouter>); }
beforeEach(() => {
  clearAllCachedResources(); vi.clearAllMocks(); identity.id = '125'; opened = historical;
  vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);
  vi.mocked(readLearnerJson).mockImplementation(async url => plan(new URL(url, 'http://localhost').searchParams.get('moduleId') ?? 'CURRENT'));
});
afterEach(() => { cleanup(); clearAllCachedResources(); vi.restoreAllMocks(); });

describe('Studio assigned-module drawer', () => {
  it.each(['CURRENT', 'HISTORY'])('excludes an explicitly optional quiz from the opened week progress (%s)', async moduleId => {
    const selected = plan(moduleId);
    const base = { id: 'READ', title: 'Required reading', type: 'reading', isQuiz: false,
      expectedHours: .23, actualHours: 0, status: 'completed' as const, durationMinutes: null,
      quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true, pointNumber: 2 };
    const quiz = { ...base, id: 'QUIZ', type: 'quiz', isQuiz: true, expectedHours: 0,
      status: 'not-started' as const, studio: { optionalQuiz: true } };
    opened = { ...selected, selectedWeek: { ...selected.selectedWeek!, activities: [base, quiz] } };
    const before = JSON.stringify(opened);
    view();
    await screen.findByRole('button', { name: /Current planned module/ });
    if (moduleId === 'HISTORY') fireEvent.click(screen.getByRole('button', { name: /Historical module/ }));
    const selectedButton = screen.getByRole('button', { name: new RegExp(`${moduleId} learning week 1`) });
    expect(within(selectedButton).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100');
    expect(JSON.stringify(opened)).toBe(before);
  });

  it.each(['CURRENT', 'HISTORY'])('uses the opened week required progress and updates after completion (%s)', async moduleId => {
    const selected = plan(moduleId);
    const base = { id: 'READ', title: 'Required reading', type: 'reading', isQuiz: false,
      expectedHours: 1, actualHours: 1, status: 'completed' as const, durationMinutes: null,
      quizDuration: null, quizTimeUnit: null, ksbCodes: [], contentAvailable: true, pointNumber: 1 };
    opened = { ...selected, selectedWeek: { ...selected.selectedWeek!, activities: [base,
      { ...base, id: 'QUIZ', title: 'Required quiz', type: 'quiz', isQuiz: true, expectedHours: 0, status: 'not-started' },
      { ...base, id: 'OPTIONAL', expectedHours: 0, pointNumber: null },
      { ...base, id: 'POSTER', expectedHours: .05, pointNumber: null, sourceContentType: 'poster', status: 'not-started' },
    ] } };
    const original = opened;
    const before = JSON.stringify(original);
    const page = view();
    await screen.findByRole('button', { name: /Current planned module/ });
    if (moduleId === 'HISTORY') fireEvent.click(screen.getByRole('button', { name: /Historical module/ }));
    const selectedButton = screen.getByRole('button', { name: new RegExp(`${moduleId} learning week 1`) });
    expect(within(selectedButton).getByText('50%')).toBeVisible();
    expect(within(selectedButton).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '50');
    opened = { ...opened, selectedWeek: { ...opened.selectedWeek!,
      activities: opened.selectedWeek!.activities.map(a => a.id === 'QUIZ' ? { ...a, status: 'completed' } : a) } };
    page.rerender(<MemoryRouter><StudioWeekMenu onClose={close} /><Location /></MemoryRouter>);
    expect(within(selectedButton).getByText('100%')).toBeVisible();
    expect(within(selectedButton).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100');
    expect(readLearnerJson).toHaveBeenCalledTimes(1);
    expect(JSON.stringify(original)).toBe(before);
  });

  it('lists all assigned modules and initially expands the canonical current module', async () => {
    view();
    expect(await screen.findByRole('button', { name: /Current planned module/ })).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('button', { name: /Historical module/ })).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByRole('button', { name: /Future module/ })).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByRole('button', { name: /CURRENT learning week 1/ })).not.toHaveAttribute('aria-current');
    expect(screen.getByRole('button', { name: /CURRENT learning week 2/ })).toBeVisible();
    expect(readLearnerJson).toHaveBeenCalledExactlyOnceWith('/learner_api/studio/commercial/125/home/?preferCurrent=1');
    const drawer = screen.getByRole('dialog', { name: 'Modules & weeks' });
    expect(within(drawer).queryByText('More in Studio')).toBeNull();
    expect(within(drawer).getAllByRole('link')).toHaveLength(1);
    expect(within(drawer).getByRole('link', { name: 'Calendar' })).toHaveAttribute('href', '/studio/calendar');
    for (const name of ['Coaching & Reviews', 'Notifications', 'Switch to Tab View', 'Sign out']) {
      expect(within(drawer).queryByRole('button', { name })).toBeNull();
    }
  });
  it('reuses the Home cache and does not fetch other modules when toggled or reopened', async () => {
    await fetchStudioHome('commercial', '125');
    const rendered = view();
    const module = await screen.findByRole('button', { name: /Current planned module/ });
    fireEvent.click(module); expect(screen.queryByRole('button', { name: /CURRENT learning week 1/ })).toBeNull();
    fireEvent.click(module); expect(screen.getByRole('button', { name: /CURRENT learning week 1/ })).toBeVisible();
    rendered.unmount(); view(); await screen.findByRole('button', { name: /Current planned module/ });
    expect(readLearnerJson).toHaveBeenCalledTimes(1);
  });
  it('navigates to a canonical week and closes the drawer', async () => {
    view(); fireEvent.click(await screen.findByRole('button', { name: /CURRENT learning week 2/ }));
    expect(close).toHaveBeenCalledOnce();
    expect(screen.getByLabelText('Location')).toHaveTextContent('/studio/week/CURRENT/slot%3ACURRENT%3A2');
  });
  it('shows the already-opened module immediately without a loading state or duplicate request', async () => {
    view(); fireEvent.click(await screen.findByRole('button', { name: /Historical module/ }));
    const selected = screen.getByRole('button', { name: /HISTORY learning week 1/ });
    expect(selected).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByText(/Loading weeks/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Historical module/ }));
    fireEvent.click(screen.getByRole('button', { name: /Historical module/ }));
    fireEvent.click(await screen.findByRole('button', { name: /HISTORY learning week 1/ }));
    expect(readLearnerJson).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText('Location')).toHaveTextContent('/studio/week/HISTORY/slot%3AHISTORY%3A1');
    expect(close).toHaveBeenCalledOnce();
  });
  it('loads an unopened module on demand and reuses it when reopened', async () => {
    view(); fireEvent.click(await screen.findByRole('button', { name: /Future module/ }));
    await screen.findByRole('button', { name: /FUTURE learning week 1/ });
    expect(readLearnerJson).toHaveBeenLastCalledWith('/learner_api/weekly-presentation/commercial/125/?preferCurrent=0&moduleId=FUTURE', { revalidate: true, ttlMs: 0 });
    fireEvent.click(screen.getByRole('button', { name: /Future module/ }));
    fireEvent.click(screen.getByRole('button', { name: /Future module/ }));
    expect(screen.getByRole('button', { name: /FUTURE learning week 1/ })).toBeVisible();
    expect(readLearnerJson).toHaveBeenCalledTimes(2);
  });
  it('keeps the module list available when another module fails and supports retry', async () => {
    view(); await screen.findByRole('button', { name: /Future module/ });
    vi.mocked(readLearnerJson).mockRejectedValueOnce(new Error('Weeks unavailable'));
    fireEvent.click(screen.getByRole('button', { name: /Future module/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Weeks unavailable');
    expect(screen.getByRole('button', { name: /Current planned module/ })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('button', { name: /FUTURE learning week 1/ })).toBeVisible();
    expect(readLearnerJson).toHaveBeenCalledTimes(3);
  });
  it('shows an empty assigned plan instead of falling back to the opened historical module', async () => {
    vi.mocked(readLearnerJson).mockResolvedValue({ modules: [], weeks: [], selectedWeek: null });
    view(); expect(await screen.findByText('No modules are available in your learning plan.')).toBeVisible();
    expect(screen.queryByText('Historical module')).toBeNull();
  });
  it('shows loading until the canonical current selection arrives', async () => {
    let finish!: (value: WeeklyLearningResponse) => void;
    vi.mocked(readLearnerJson).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    view(); const drawer = within(screen.getByRole('dialog', { name: 'Modules & weeks' }));
    expect(drawer.getByRole('status')).toHaveTextContent('Loading modules');
    expect(screen.queryByText('Historical module')).toBeNull();
    finish(plan('CURRENT')); await screen.findByRole('button', { name: /Current planned module/ });
    expect(drawer.queryByRole('status')).toBeNull();
  });
  it('reports a failed current-plan read and retries without using historical data', async () => {
    vi.mocked(readLearnerJson).mockRejectedValueOnce(new Error('Current plan unavailable'));
    view(); expect(await screen.findByRole('alert')).toHaveTextContent('Current plan unavailable');
    expect(screen.queryByText('Historical module')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await screen.findByRole('button', { name: /Current planned module/ });
    expect(readLearnerJson).toHaveBeenCalledTimes(2);
  });
  it('never displays the previous learner plan after identity changes', async () => {
    const rendered = view(); await screen.findByRole('button', { name: /Current planned module/ });
    identity.id = '126'; vi.mocked(readLearnerJson).mockResolvedValue({ modules: [], weeks: [], selectedWeek: null });
    rendered.rerender(<MemoryRouter><StudioWeekMenu onClose={close} /><Location /></MemoryRouter>);
    expect(screen.queryByText('Current planned module')).toBeNull();
    await waitFor(() => expect(readLearnerJson).toHaveBeenLastCalledWith('/learner_api/studio/commercial/126/home/?preferCurrent=1'));
    await screen.findByText('No modules are available in your learning plan.');
  });
});
