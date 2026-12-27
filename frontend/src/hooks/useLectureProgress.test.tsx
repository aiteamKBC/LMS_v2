import { cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchLectureProgress, peekLectureProgress } from '@/api/lectureProgress';
import { lectureSummaryFixture } from '@/test/lectureProgressFixture';
import type { LearnerKind } from '@/api/learnerDetail';
import { useLectureProgress } from './useLectureProgress';

vi.mock('@/api/lectureProgress', () => ({ fetchLectureProgress: vi.fn(), peekLectureProgress: vi.fn() }));
beforeEach(() => { vi.resetAllMocks(); vi.stubGlobal('fetch', vi.fn(() => { throw new Error('Unexpected HTTP request'); })); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('lecture progress read isolation', () => {
  it.each<LearnerKind>(['commercial', 'apprenticeship'])('loads the compact Attendance summary for %s', async kind => {
    vi.mocked(fetchLectureProgress).mockResolvedValue(lectureSummaryFixture());
    const { result } = renderHook(() => useLectureProgress(kind, '123', true));
    await waitFor(() => expect(result.current.progress?.percent).toBe(68.8));
    expect(fetchLectureProgress).toHaveBeenCalledWith(kind, '123', expect.any(AbortSignal), false);
    expect(fetch).not.toHaveBeenCalled();
  });

  it('does not expose another learner or kind while the next request is pending or fails', async () => {
    vi.mocked(fetchLectureProgress).mockResolvedValueOnce(lectureSummaryFixture())
      .mockRejectedValueOnce(new Error('Access denied'));
    const { result, rerender } = renderHook(({ kind, id }: { kind: LearnerKind; id: string }) => useLectureProgress(kind, id, true),
      { initialProps: { kind: 'commercial', id: '123' } });
    await waitFor(() => expect(result.current.progress?.attended).toBe(11));
    rerender({ kind: 'apprenticeship', id: '456' });
    expect(result.current.progress).toBeNull();
    await waitFor(() => expect(result.current.error).toBe('Access denied'));
    expect(result.current.progress).toBeNull();
    expect(fetchLectureProgress).toHaveBeenLastCalledWith('apprenticeship', '456', expect.any(AbortSignal), false);
  });

  it('does not show cached success as current progress after a failed refresh', async () => {
    vi.mocked(peekLectureProgress).mockReturnValue(lectureSummaryFixture());
    vi.mocked(fetchLectureProgress).mockRejectedValue(new Error('Unavailable'));
    const { result } = renderHook(() => useLectureProgress('commercial', '123', true));
    await waitFor(() => expect(result.current.error).toBe('Unavailable'));
    expect(result.current.progress).toBeNull();
  });

  it('does not fetch for disabled onboarding cards or inactive dashboard tabs', () => {
    const { rerender } = renderHook(({ enabled, active }) => useLectureProgress('commercial', '123', enabled, active),
      { initialProps: { enabled: false, active: true } });
    expect(fetchLectureProgress).not.toHaveBeenCalled();
    rerender({ enabled: true, active: false });
    expect(fetchLectureProgress).not.toHaveBeenCalled();
  });
});
