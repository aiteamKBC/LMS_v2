import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { readLearnerJson } from '@/api/learnerRead';
import { useHistoricalAssignments, type HistoricalAssignment } from './useHistoricalAssignments';

vi.mock('@/api/learnerRead', () => ({ readLearnerJson: vi.fn() }));
afterEach(() => { cleanup(); vi.resetAllMocks(); vi.useRealTimers(); });
const row = { id: 'aptem:92:evidence:1', activityId: 'aptem:92:evidence:1', title: 'Original file.pdf',
  moduleTitle: 'Module', month: '2026-01', dateCompleted: '2026-01-15', submittedAt: '2026-01-16T12:00:00Z',
  status: 'accepted', submissionOrigin: 'imported_legacy' } satisfies HistoricalAssignment;

it('reads only the opened learner and does not poll, refetch on focus, or read details for every file', async () => {
  vi.useFakeTimers();
  vi.mocked(readLearnerJson).mockResolvedValue({ assignments: [row] });
  const { result } = renderHook(() => useHistoricalAssignments('commercial', '125'));
  await act(async () => {});
  expect(result.current.rows).toEqual([row]);
  await act(async () => { vi.advanceTimersByTime(10 * 60_000); window.dispatchEvent(new Event('focus')); });
  expect(readLearnerJson).toHaveBeenCalledTimes(1);
  expect(vi.mocked(readLearnerJson).mock.calls[0][0]).toBe('/learner_api/reflection/submissions/?learnerKind=commercial&learnerId=125&view=assignments');
});

it('clears the previous learner immediately and ignores a late response after identity changes', async () => {
  let resolveFirst!: (value: { assignments: HistoricalAssignment[] }) => void;
  let resolveSecond!: (value: { assignments: HistoricalAssignment[] }) => void;
  vi.mocked(readLearnerJson).mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve; }))
    .mockImplementationOnce(() => new Promise(resolve => { resolveSecond = resolve; }));
  const { result, rerender } = renderHook(({ id }) => useHistoricalAssignments('commercial', id), { initialProps: { id: '125' } });
  const signal = vi.mocked(readLearnerJson).mock.calls[0][1]?.signal;
  rerender({ id: '126' });
  expect(signal?.aborted).toBe(true);
  expect(result.current.rows).toEqual([]);
  await act(async () => { resolveFirst({ assignments: [row] }); });
  expect(result.current.rows).toEqual([]);
  await act(async () => { resolveSecond({ assignments: [] }); });
  expect(result.current.rows).toEqual([]);
  expect(result.current.loading).toBe(false);
});
