import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { clearAllCachedResources } from '@/api/cachedRequest';
import { catalogueModuleActive } from '../useCatalogueActivity';
import { useModuleCatalogueStatus } from '../useModuleCatalogueStatus';

const { meetings, activity } = vi.hoisted(() => ({ meetings: vi.fn(), activity: vi.fn() }));
vi.mock('@/lib/curriculumApi', () => ({
  fetchCurriculumTeamsMeetingSummaries: meetings,
  subscribeCurriculumRemoteWrites: () => () => {},
  UNKNOWN_WRITE_PATH: '*',
}));
vi.mock('@/api/moduleCatalogueActivity', () => ({ fetchModuleCatalogueActivity: activity }));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  clearAllCachedResources();
});

const facts = (lastLiveDate: string) => ({ A: { startDate: '2026-09-18', lastLiveDate, source: 'new_lms' } });
const counts = (upcomingCount: number) => [{ moduleCatalogueId: 'A', upcomingCount }];

describe('Module Builder catalogue after a session is removed', () => {
  it('reads both values again when leaving the editor with unchanged module dates', async () => {
    activity.mockResolvedValueOnce(facts('2026-12-18')).mockResolvedValueOnce(facts('2026-12-11'));
    meetings.mockResolvedValueOnce(counts(1)).mockResolvedValueOnce(counts(0));
    const { result, rerender } = renderHook((editing: boolean) =>
      useModuleCatalogueStatus('same-module-dates', 'account', editing), { initialProps: false });
    const active = () => catalogueModuleActive(result.current.activity.data?.A, '2026-12-16');
    await waitFor(() => expect(active()).toBe(true));
    expect(result.current.teamsMeetings).toEqual(counts(1));
    rerender(true);
    expect(meetings).toHaveBeenCalledTimes(1);
    rerender(false);
    await waitFor(() => expect(result.current.teamsMeetings).toEqual(counts(0)));
    expect(meetings).toHaveBeenLastCalledWith(expect.any(AbortSignal), { revalidate: true });
    expect(result.current.activity.data?.A.lastLiveDate).toBe('2026-12-11');
    expect(active()).toBe(false);
  });

  it('ignores a late pre-edit response and shows a retry if the new read fails', async () => {
    activity.mockResolvedValue(facts('2026-12-11'));
    let finishOld!: (rows: ReturnType<typeof counts>) => void;
    meetings.mockReturnValueOnce(new Promise(resolve => { finishOld = resolve; }))
      .mockRejectedValueOnce(new Error('unavailable')).mockResolvedValueOnce(counts(0));
    const { result, rerender } = renderHook((editing: boolean) =>
      useModuleCatalogueStatus('module', 'account', editing), { initialProps: false });
    rerender(true);
    rerender(false);
    await waitFor(() => expect(result.current.meetingsError).toBeTruthy());
    act(() => result.current.reloadMeetings());
    await waitFor(() => expect(result.current.teamsMeetings).toEqual(counts(0)));
    await act(async () => finishOld(counts(1)));
    expect(result.current.teamsMeetings).toEqual(counts(0));
    expect(result.current.meetingsError).toBeFalsy();
  });
});
