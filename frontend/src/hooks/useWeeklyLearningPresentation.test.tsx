import { cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { readLearnerJson } from '@/api/learnerRead';
import { useWeeklyLearningPresentation } from './useWeeklyLearningPresentation';
import type { WeeklyLearningResponse } from '@/api/weeklyLearning';

vi.mock('@/api/learnerRead', async importOriginal => ({ ...await importOriginal<typeof import('@/api/learnerRead')>(), readLearnerJson: vi.fn() }));
beforeEach(() => { clearAllCachedResources(); vi.mocked(readLearnerJson).mockReset(); });
afterEach(cleanup);

function response(moduleId: string, slot: number, enabled: boolean): WeeklyLearningResponse {
  const weekId = `slot:${moduleId}:${slot}`;
  return { modules: [{ id: moduleId, title: 'Sample module' }], showRequiredActivitiesOnly: enabled,
    weeks: [{ id: weekId, moduleId, weekNumber: slot, slotNumber: slot, kind: 'live-session', title: 'Sample week',
      startDate: '2026-12-01', endDate: '2026-12-07', status: 'current', progress: 0, completedActivities: 0,
      totalActivities: 0, attendance: 'unmarked', sessionState: 'unmarked', holidayNote: '', holidays: [] }],
    selectedWeek: { weekId, liveSession: null, activities: [], summary: { ksbCount: 0, achievedKsbCount: 0,
      otjhHours: 0, plannedOtjhHours: 0, untimedActivities: 0 } } };
}

it.each(['commercial', 'apprenticeship'] as const)('revalidates admin policy on entry, week/module changes and learner changes (%s)', async kind => {
    vi.mocked(readLearnerJson).mockResolvedValue(response('M1', 1, true));
    const view = renderHook(({ id, module, week }) => useWeeklyLearningPresentation(kind, id, module, true, false, week),
      { initialProps: { id: '11', module: 'M1', week: 'slot:M1:1' } });
    await waitFor(() => expect(view.result.current.real?.showRequiredActivitiesOnly).toBe(true));
    expect(readLearnerJson).toHaveBeenLastCalledWith(
      `/learner_api/dashboard-weekly-presentation/${kind}/11/?preferCurrent=0&navigation=module&moduleId=M1&weekId=slot%3AM1%3A1`,
      { revalidate: true, ttlMs: 0 });
    vi.mocked(readLearnerJson).mockResolvedValue(response('M2', 2, false));
    view.rerender({ id: '11', module: 'M2', week: 'slot:M2:2' });
    expect(view.result.current.real).toBeNull();
    await waitFor(() => expect(view.result.current.real?.showRequiredActivitiesOnly).toBe(false));
    expect(String(vi.mocked(readLearnerJson).mock.lastCall?.[0])).toContain('moduleId=M2&weekId=slot%3AM2%3A2');
    view.rerender({ id: '12', module: 'M2', week: 'slot:M2:2' });
    expect(view.result.current.real).toBeNull();
    await waitFor(() => expect(view.result.current.real?.id).toBe('12'));
    view.unmount();
    vi.mocked(readLearnerJson).mockResolvedValue(response('M2', 2, true));
    const revisited = renderHook(() => useWeeklyLearningPresentation(kind, '12', 'M2', true, false, 'slot:M2:2'));
    expect(revisited.result.current.real).toBeNull();
    await waitFor(() => expect(revisited.result.current.real?.showRequiredActivitiesOnly).toBe(true));
    expect(readLearnerJson).toHaveBeenCalledTimes(4);
});

it('reports failed policy reads without falling back to the unfiltered endpoint', async () => {
  vi.mocked(readLearnerJson).mockRejectedValue(new Error('Policy unavailable'));
  const view = renderHook(() => useWeeklyLearningPresentation('commercial', '11', 'M1'));
  await waitFor(() => expect(view.result.current.loadError).toBe('Policy unavailable'));
  expect(view.result.current.real).toBeNull();
  expect(readLearnerJson).toHaveBeenCalledTimes(1);
  expect(String(vi.mocked(readLearnerJson).mock.lastCall?.[0])).toContain('/dashboard-weekly-presentation/');
});

it('rejects a response for a different selected module or week', async () => {
  vi.mocked(readLearnerJson).mockResolvedValue(response('OTHER', 3, true));
  const view = renderHook(() => useWeeklyLearningPresentation('commercial', '11', 'M1', true, false, 'slot:M1:1'));
  await waitFor(() => expect(view.result.current.loadError).toContain('week response was incomplete'));
  expect(view.result.current.real).toBeNull();
});
