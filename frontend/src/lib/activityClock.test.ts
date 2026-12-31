import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { startActivityClock } from './activityClock';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

it('counts prepared playback immediately during a 22-second activation request', async () => {
  let acknowledge!: () => void;
  const pending = new Promise<void>(resolve => { acknowledge = resolve; });
  let seconds = 0;
  const clock = startActivityClock({ countInBackground: true, waitForActive: false,
    onActive: active => active ? pending : Promise.resolve(),
    onElapsed: n => { seconds += n; }, remainder: { milliseconds: 0 } });
  vi.advanceTimersByTime(22000);
  expect(seconds).toBe(22);
  acknowledge(); await pending;
  vi.advanceTimersByTime(5000);
  expect(seconds).toBe(27);
  clock.stop();
});

it('retains a short playback interval when paused before acknowledgement and never restarts it', async () => {
  let acknowledge!: () => void;
  const pending = new Promise<void>(resolve => { acknowledge = resolve; });
  const observed: [number, number][] = [];
  let seconds = 0;
  const clock = startActivityClock({ countInBackground: true, waitForActive: false,
    onActive: active => active ? pending : Promise.resolve(),
    onInterval: (a, b) => observed.push([a, b]),
    onElapsed: n => { seconds += n; }, remainder: { milliseconds: 0 } });
  vi.advanceTimersByTime(5000); clock.stop();
  vi.advanceTimersByTime(17000); acknowledge(); await pending;
  vi.advanceTimersByTime(5000);
  expect(seconds).toBe(5);
  expect(observed.reduce((sum, [a, b]) => sum+b-a, 0)).toBe(5000);
});

it('keeps the confirmation gate for unprepared sessions and other activities', async () => {
  let acknowledge!: () => void;
  const pending = new Promise<void>(resolve => { acknowledge = resolve; });
  let seconds = 0;
  const clock = startActivityClock({ countInBackground: true,
    onActive: active => active ? pending : Promise.resolve(),
    onElapsed: n => { seconds += n; }, remainder: { milliseconds: 0 } });
  vi.advanceTimersByTime(22000); expect(seconds).toBe(0);
  acknowledge(); await pending;
  vi.advanceTimersByTime(5000); expect(seconds).toBe(5);
  clock.stop();
});
