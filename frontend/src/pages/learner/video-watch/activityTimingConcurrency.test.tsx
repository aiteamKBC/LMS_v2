import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useRef } from 'react';
import { activityTimerStorageKey, readActivityTimer } from '@/lib/activityTimer';
import { useActivityTimerState, useActivityTimeTracking } from './useActivityTimeTracking';

vi.mock('@/api/timeTracking', () => ({
  startTimeTracking: vi.fn(), resumeTimeTracking: vi.fn(), checkpointTimeTracking: vi.fn(),
}));
vi.mock('@/lib/rewardTracking', () => ({ observeRewardInterval: vi.fn(), flushRewardObservations: vi.fn() }));
const key = activityTimerStorageKey('apprenticeship', '42', 'READ-CONCURRENT');
function View({ active }: { active: boolean }) {
  const timer = useActivityTimerState(key);
  const inFlight = useRef(false);
  useActivityTimeTracking({ timer, timerStorageKey: key, componentId: 'READ-CONCURRENT', kind: 'apprenticeship', learnerId: '42',
    isVideo: false, isAudio: false, trackingMode: 'visible_page', startEnabled: false, trackingGeneration: 0,
    syncEnabled: false, completionInFlightRef: inFlight, clockActive: active, countInBackground: false, pauseOnUnload: true, onError: vi.fn() });
  return null;
}
beforeEach(() => { localStorage.clear(); vi.useFakeTimers(); });
afterEach(() => { cleanup(); vi.useRealTimers(); });

it('resumes a sequential cross-view visit without adding the draft twice', () => {
  const tab = render(<View active />);
  act(() => vi.advanceTimersByTime(10000));
  tab.unmount();
  render(<View active />);
  act(() => vi.advanceTimersByTime(5000));
  expect(readActivityTimer(key)?.elapsedSeconds).toBe(15);
});

// Acceptance gate: deliberately retains the required invariant. If red, the
// existing snapshot-based canonical timer needs an agreed concurrency contract;
// do not substitute max/sum or change this expectation to conceal lost time.
it('preserves sequential visible reading when two views were already mounted', () => {
  const tab = render(<View active />);
  const studio = render(<View active={false} />);
  act(() => vi.advanceTimersByTime(10000));
  tab.rerender(<View active={false} />);
  studio.rerender(<View active />);
  act(() => vi.advanceTimersByTime(5000));
  expect(readActivityTimer(key)?.elapsedSeconds).toBe(15);
});
