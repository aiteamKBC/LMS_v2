import { beforeEach, expect, it, vi } from 'vitest';
import { peekLearnerJson, readLearnerJson } from '@/api/learnerRead';
import { freeCourseHours, sumFreeCourseHours } from './freeCourseHours';

vi.mock('@/api/learnerRead', () => ({ peekLearnerJson: vi.fn(), readLearnerJson: vi.fn() }));
beforeEach(() => vi.resetAllMocks());

it('sums awarded seconds only, keeping planned hours and completion counts separate', () => {
  expect(sumFreeCourseHours({ freeCourses: [
    { freeCourseId: 'A', acceptedActualSeconds: 3600, plannedHours: 20 },
    { freeCourseId: 'B', acceptedActualSeconds: 1800 },
    { freeCourseId: 'C', completedActivities: 3, plannedHours: 9 },
  ] })).toBe(1.5);
  expect(sumFreeCourseHours({ freeCourses: [] })).toBe(0);
});

it.each([null, {}, { freeCourses: null },
  { freeCourses: [{ freeCourseId: 'A', acceptedActualSeconds: null }] },
  { freeCourses: [{ freeCourseId: 'A', acceptedActualSeconds: -1 }] },
  { freeCourses: [{ freeCourseId: 'A', acceptedActualSeconds: '3600' }] },
  { freeCourses: [{ freeCourseId: 'A' }, { freeCourseId: 'A' }] },
])('rejects incomplete or duplicate source data instead of showing a false total: %j', payload => {
  expect(() => sumFreeCourseHours(payload)).toThrow();
});

it.each(['commercial', 'apprenticeship'] as const)('scopes %s reads, cancellation and refresh to the selected learner', async kind => {
  vi.mocked(readLearnerJson).mockResolvedValue({ freeCourses: [{ freeCourseId: 'A', acceptedActualSeconds: 7200 }] });
  const controller = new AbortController();
  expect(await freeCourseHours.read(kind, '42', controller.signal, true)).toBe(2);
  expect(readLearnerJson).toHaveBeenCalledWith(`/learner_api/free-courses/${kind}/42/`, { signal: controller.signal, revalidate: true, ttlMs: 30_000 });
  vi.mocked(peekLearnerJson).mockReturnValue({ invalid: true });
  expect(freeCourseHours.peek(kind, '43')).toBeUndefined();
  expect(peekLearnerJson).toHaveBeenCalledWith(`/learner_api/free-courses/${kind}/43/`);
});
