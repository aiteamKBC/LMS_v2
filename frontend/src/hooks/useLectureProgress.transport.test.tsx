import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { invalidateLearnerReads } from '@/api/learnerRead';
import { fetchAttendanceWorkspace } from '@/api/attendanceLectures';
import { summaryModuleProgress } from '@/api/lectureProgress';
import { lectureSummaryFixture, lectureProgressFixture } from '@/test/lectureProgressFixture';
import { useLectureProgress } from './useLectureProgress';

const response = (body: unknown) => ({ ok: true, status: 200, json: async () => body }) as Response;
beforeEach(() => invalidateLearnerReads());
afterEach(() => { cleanup(); invalidateLearnerReads(); vi.unstubAllGlobals(); });

describe('compact attendance transport', () => {
  it('shares summary requests across cards, refreshes after invalidation, and never loads activities', async () => {
    const summary = lectureSummaryFixture();
    const fetch = vi.fn().mockResolvedValue(response(summary));
    vi.stubGlobal('fetch', fetch);
    const { result } = renderHook(() => ({
      home: useLectureProgress('commercial', '101', true),
      dashboard: useLectureProgress('commercial', '101', true),
    }));
    await waitFor(() => expect(result.current.home.progress?.attended).toBe(11));
    expect(result.current.dashboard.progress?.percent).toBe(68.8);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch).toHaveBeenCalledWith('/learner_api/attendance/commercial/101/progress/', expect.objectContaining({ credentials: 'include' }));
    fetch.mockResolvedValue(response({ ...summary, programme: { ...summary.programme, attended: 12, percent: 75 } }));
    act(() => invalidateLearnerReads());
    await waitFor(() => expect(result.current.dashboard.progress?.attended).toBe(12));
    expect(result.current.home.progress?.percent).toBe(75);
    expect(fetch.mock.calls.every(([url]) => String(url).endsWith('/progress/'))).toBe(true);
    expect(result.current.home.data).not.toHaveProperty('lectures');
  });

  it('keeps summary cache entries separate for learners and learner types', async () => {
    const fetch = vi.fn().mockResolvedValue(response(lectureSummaryFixture()));
    vi.stubGlobal('fetch', fetch);
    const { result } = renderHook(() => [
      useLectureProgress('commercial', '101', true),
      useLectureProgress('commercial', '102', true),
      useLectureProgress('apprenticeship', '101', true),
    ]);
    await waitFor(() => expect(result.current.every(read => read.progress !== null)).toBe(true));
    expect(fetch.mock.calls.map(([url]) => url).sort()).toEqual([
      '/learner_api/attendance/apprenticeship/101/progress/',
      '/learner_api/attendance/commercial/101/progress/',
      '/learner_api/attendance/commercial/102/progress/',
    ]);
  });

  it('preserves the separate full workspace request for Attendance', async () => {
    const workspace = lectureProgressFixture();
    const fetch = vi.fn().mockResolvedValue(response(workspace));
    vi.stubGlobal('fetch', fetch);
    expect((await fetchAttendanceWorkspace('commercial', '101')).lectures).toHaveLength(16);
    expect(fetch).toHaveBeenCalledWith('/learner_api/attendance/commercial/101/lectures/', expect.anything());
  });

  it('resolves explicit and historical module identities without mixing same-name deliveries', () => {
    const summary = lectureSummaryFixture();
    summary.modules.push({ moduleIds: ['legacy:module'], progress: { ...summary.programme, attended: 0, percent: 0 } });
    expect(summaryModuleProgress(summary, { id: 'legacy:subject', title: 'Module' })?.attended).toBe(0);
    expect(summaryModuleProgress(summary, { id: 'legacy:subject', title: 'Module', moduleId: 'M1' })?.attended).toBe(11);
    expect(summaryModuleProgress(summary, { id: 'current:M2', title: 'Module' })).toBeNull();
  });
});
