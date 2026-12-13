import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { readStudioPointPlan } from '@/api/studioWeekPoints';
import { readWebPointPlan, type WebPointPlan } from '@/api/webWeekPoints';
import { useWebPointPlan } from '@/hooks/useWebPointPlan';
import { useStudioPointPlan } from './useStudioPointPlan';

vi.mock('@/api/studioWeekPoints', () => ({ readStudioPointPlan: vi.fn() }));
vi.mock('@/api/webWeekPoints', () => ({ readWebPointPlan: vi.fn() }));
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(readStudioPointPlan).mockResolvedValue({ weeks: {} });
  vi.mocked(readWebPointPlan).mockResolvedValue({ weeks: {} });
});
it('refreshes only Studio on its save, and refreshes both for a shared fallback change', async () => {
  renderHook(() => ({ studio: useStudioPointPlan('commercial', '7'), tab: useWebPointPlan('commercial', '7') }));
  await waitFor(() => expect(readStudioPointPlan).toHaveBeenCalledTimes(1));
  act(() => window.dispatchEvent(new Event('studio-points-updated')));
  await waitFor(() => expect(readStudioPointPlan).toHaveBeenCalledTimes(2));
  expect(readWebPointPlan).toHaveBeenCalledTimes(1);
  act(() => window.dispatchEvent(new Event('web-points-updated')));
  await waitFor(() => expect(readStudioPointPlan).toHaveBeenCalledTimes(3));
  expect(readWebPointPlan).toHaveBeenCalledTimes(2);
});
it('never exposes the previous learner response after identity changes', async () => {
  let resolve!: (value: WebPointPlan) => void;
  vi.mocked(readStudioPointPlan).mockImplementationOnce(() => new Promise(done => { resolve = done; }));
  const view = renderHook(({ id }) => useStudioPointPlan('apprenticeship', id), { initialProps: { id: '7' } });
  view.rerender({ id: '8' });
  await waitFor(() => expect(view.result.current.data).toEqual({ weeks: {} }));
  await act(async () => resolve({ weeks: { OLD: { moduleId: 'M1', points: [{ id: 'OLD', title: 'Previous learner', componentIds: ['R1'] }] } } }));
  expect(view.result.current.data).toEqual({ weeks: {} });
  expect(readStudioPointPlan).toHaveBeenLastCalledWith('apprenticeship', '8', expect.any(AbortSignal), false);
  expect(view.result.current.error).toBe('');
});
