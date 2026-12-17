import type { LearnerKind } from '@/api/learnerDetail';
import { peekLearnerJson, readLearnerJson } from '@/api/learnerRead';
import type { HomeProgressCount } from '@/api/learnerOverview';

const path = (kind: LearnerKind, id: string) => `/learner_api/free-courses/${kind}/${encodeURIComponent(id)}/`;

/** Use the same awarded seconds as the assigned Free Courses cards.
 * The list endpoint omits acceptedActualSeconds when a course has no award.
 * A missing/malformed list is an error, never a fabricated zero total.
 */
export function sumFreeCourseHours(payload: unknown): number {
  if (!payload || typeof payload !== 'object' || !('freeCourses' in payload) || !Array.isArray(payload.freeCourses)) {
    throw new Error('Free Course hours are unavailable. Please try again.');
  }
  const ids = new Set<string>();
  let seconds = 0;
  for (const course of payload.freeCourses) {
    if (!course || typeof course.freeCourseId !== 'string' || !course.freeCourseId || ids.has(course.freeCourseId)) {
      throw new Error('Free Course hours are incomplete. Please try again.');
    }
    ids.add(course.freeCourseId);
    const value = course.acceptedActualSeconds === undefined ? 0 : course.acceptedActualSeconds;
    if (!Number.isSafeInteger(value) || value < 0 || !Number.isSafeInteger(seconds + value)) {
      throw new Error('Free Course hours are incomplete. Please try again.');
    }
    seconds += value;
  }
  return seconds / 3600;
}

export const freeCourseHours = {
  async read(kind: LearnerKind, id: string, signal?: AbortSignal, fresh = false) {
    return sumFreeCourseHours(await readLearnerJson<unknown>(path(kind, id), { signal, revalidate: fresh, ttlMs: 30_000 }));
  },
  peek(kind: LearnerKind, id: string) {
    const cached = peekLearnerJson<unknown>(path(kind, id));
    if (cached === undefined) return undefined;
    try { return sumFreeCourseHours(cached); } catch { return undefined; }
  },
};

export type FreeCourseProgress = {
  hours: number;
  activities: HomeProgressCount;
  modules: HomeProgressCount;
};

/** Independent counts and hours for Home's Free Courses section and combined total. */
export function sumFreeCourseProgress(payload: unknown): FreeCourseProgress {
  const hours = sumFreeCourseHours(payload);
  const courses = (payload as { freeCourses: Record<string, unknown>[] }).freeCourses;
  const activities = { completed: 0, total: 0 };
  const modules = { completed: 0, total: courses.length };
  for (const course of courses) {
    const total = course.activityCount;
    const completed = course.completedActivities;
    if (typeof total !== 'number' || !Number.isSafeInteger(total) || total < 0
      || typeof completed !== 'number' || !Number.isSafeInteger(completed) || completed < 0 || completed > total
      || !Number.isSafeInteger(activities.total + total) || !Number.isSafeInteger(activities.completed + completed)) {
      throw new Error('Free Course progress is incomplete. Please try again.');
    }
    activities.total += total;
    activities.completed += completed;
    if (total > 0 && completed === total) modules.completed += 1;
  }
  return { hours, activities, modules };
}

export const freeCourseProgress = {
  async read(kind: LearnerKind, id: string, signal?: AbortSignal, fresh = false) {
    return sumFreeCourseProgress(await readLearnerJson<unknown>(path(kind, id), { signal, revalidate: fresh, ttlMs: 30_000 }));
  },
  peek(kind: LearnerKind, id: string) {
    const cached = peekLearnerJson<unknown>(path(kind, id));
    if (cached === undefined) return undefined;
    try { return sumFreeCourseProgress(cached); } catch { return undefined; }
  },
};
