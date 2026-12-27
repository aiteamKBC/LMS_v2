import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { learningFetch } from '@/lib/personalLearning';
import { invalidateLearnerReads, readLearnerJson } from '../learnerRead';

vi.mock('@/lib/personalLearning', () => ({ learningFetch: vi.fn() }));

const response = (data: unknown, status = 200) => ({
  ok: status === 200, status, json: async () => data,
}) as Response;
const initial = '/learner_api/dashboard/apprenticeship/101/weekly/plan/?navigation=module&preferCurrent=1';

beforeEach(() => {
  vi.useFakeTimers();
  vi.mocked(learningFetch).mockReset();
  invalidateLearnerReads();
});

afterEach(() => {
  invalidateLearnerReads();
  vi.clearAllTimers();
  vi.useRealTimers();
});

describe.each(['commercial', 'apprenticeship'])('%s Weekly Learning request budget', kind => {
  it.each([
    'weekly/plan/',
    'weekly/plan/?navigation=module&preferCurrent=1',
    'weekly/plan/slot%3AM1%3A2/?moduleId=M1',
  ])('accepts a successful %s read after connection checkout', async route => {
    const data = { weeks: [], selectedWeek: null };
    vi.mocked(learningFetch).mockImplementation(() => new Promise(resolve => {
      setTimeout(() => resolve(response(data)), 70_000);
    }));
    const settled = vi.fn();
    const result = readLearnerJson(`/learner_api/dashboard/${kind}/101/${route}`).then(settled, settled);
    await vi.advanceTimersByTimeAsync(45_000);
    expect(settled).not.toHaveBeenCalled();
    expect(vi.mocked(learningFetch).mock.calls[0][1]?.signal?.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(25_000);
    await result;
    expect(settled).toHaveBeenCalledWith(data);
    expect(learningFetch).toHaveBeenCalledTimes(1);
  });
});

it('still times out a stalled weekly read and allows a fresh retry', async () => {
  vi.mocked(learningFetch).mockImplementation(() => new Promise(() => {}));
  const rejected = vi.fn();
  const result = readLearnerJson(initial).catch(rejected);
  await vi.advanceTimersByTimeAsync(119_999);
  expect(rejected).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(1);
  await result;
  expect(rejected).toHaveBeenCalledWith(expect.objectContaining({ code: 'timeout' }));
  expect(vi.mocked(learningFetch).mock.calls[0][1]?.signal?.aborted).toBe(true);
  vi.mocked(learningFetch).mockResolvedValue(response({ weeks: [] }));
  await expect(readLearnerJson(initial)).resolves.toEqual({ weeks: [] });
  expect(learningFetch).toHaveBeenCalledTimes(2);
});

it.each([
  '/learner_api/calendar/apprenticeship/101/',
  '/learner_api/dashboard/apprenticeship/101/header/',
  '/learner_api/dashboard/apprenticeship/101/weekly/plan/invalid/extra/',
])('keeps the existing short deadline for %s', async url => {
  vi.mocked(learningFetch).mockImplementation(() => new Promise(() => {}));
  const rejected = vi.fn();
  const result = readLearnerJson(url).catch(rejected);
  await vi.advanceTimersByTimeAsync(45_000);
  await result;
  expect(rejected).toHaveBeenCalledWith(expect.objectContaining({ code: 'timeout' }));
  expect(vi.mocked(learningFetch).mock.calls[0][1]?.signal?.aborted).toBe(true);
});

it('retains one shared deadline across a transient server retry', async () => {
  vi.mocked(learningFetch).mockImplementationOnce(() => new Promise(resolve => {
    setTimeout(() => resolve(response({ error: 'Temporarily unavailable' }, 503)), 70_000);
  })).mockImplementationOnce(() => new Promise(() => {}));
  const rejected = vi.fn();
  const result = readLearnerJson(initial).catch(rejected);
  await vi.advanceTimersByTimeAsync(70_600);
  expect(learningFetch).toHaveBeenCalledTimes(2);
  expect(rejected).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(49_400);
  await result;
  expect(rejected).toHaveBeenCalledWith(expect.objectContaining({ code: 'timeout' }));
});

it('cancels only the departing caller while another caller awaits the same weekly read', async () => {
  const data = { weeks: [] };
  vi.mocked(learningFetch).mockImplementation(() => new Promise(resolve => {
    setTimeout(() => resolve(response(data)), 70_000);
  }));
  const controller = new AbortController();
  const cancelled = readLearnerJson(initial, { signal: controller.signal }).catch(error => error.name);
  const accepted = vi.fn();
  const continuing = readLearnerJson(initial).then(accepted, accepted);
  controller.abort();
  await expect(cancelled).resolves.toBe('AbortError');
  await vi.advanceTimersByTimeAsync(70_000);
  await continuing;
  expect(accepted).toHaveBeenCalledWith(data);
  expect(learningFetch).toHaveBeenCalledTimes(1);
});
