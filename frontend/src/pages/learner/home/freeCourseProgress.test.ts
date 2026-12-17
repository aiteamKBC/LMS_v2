import { describe, expect, it, vi, beforeEach } from 'vitest';
import { sumFreeCourseProgress, freeCourseProgress } from './freeCourseHours';
import { peekLearnerJson, readLearnerJson } from '@/api/learnerRead';

vi.mock('@/api/learnerRead', () => ({ peekLearnerJson: vi.fn(), readLearnerJson: vi.fn() }));
beforeEach(() => vi.clearAllMocks());

describe('Free Course home counts', () => {
  it('counts real activities and completed courses independently of awarded hours', () => {
    expect(sumFreeCourseProgress({ freeCourses: [
      { freeCourseId: 'a', activityCount: 4, completedActivities: 4, acceptedActualSeconds: 3600 },
      { freeCourseId: 'b', activityCount: 3, completedActivities: 1 },
      { freeCourseId: 'c', activityCount: 0, completedActivities: 0 },
    ] })).toEqual({ hours: 1, activities: { completed: 5, total: 7 }, modules: { completed: 1, total: 3 } });
    expect(sumFreeCourseProgress({ freeCourses: [] })).toEqual({ hours: 0, activities: { completed: 0, total: 0 }, modules: { completed: 0, total: 0 } });
  });
  it.each([
    { activityCount: 2 }, { activityCount: -1, completedActivities: 0 },
    { activityCount: 2, completedActivities: 3 }, { activityCount: '2', completedActivities: 0 },
    { activityCount: 2.5, completedActivities: 0 }, { activityCount: 2, completedActivities: -1 },
  ])('does not invent progress from malformed counts: %j', counts => {
    expect(() => sumFreeCourseProgress({ freeCourses: [{ freeCourseId: 'a', ...counts }] })).toThrow();
  });
  it('rejects duplicate course identities before adding their counts', () => {
    const course = { freeCourseId: 'a', activityCount: 2, completedActivities: 1 };
    expect(() => sumFreeCourseProgress({ freeCourses: [course, course] })).toThrow();
  });
  it.each(['commercial', 'apprenticeship'] as const)('keeps the requested %s learner and refresh scope', async kind => {
    vi.mocked(readLearnerJson).mockResolvedValue({ freeCourses: [] });
    const controller = new AbortController();
    expect(await freeCourseProgress.read(kind, '42', controller.signal, true)).toEqual({ hours: 0, activities: { completed: 0, total: 0 }, modules: { completed: 0, total: 0 } });
    expect(readLearnerJson).toHaveBeenCalledWith(`/learner_api/free-courses/${kind}/42/`, { signal: controller.signal, revalidate: true, ttlMs: 30_000 });
    vi.mocked(peekLearnerJson).mockReturnValue({ freeCourses: [{ freeCourseId: 'a' }] });
    expect(freeCourseProgress.peek(kind, '43')).toBeUndefined();
  });
});
