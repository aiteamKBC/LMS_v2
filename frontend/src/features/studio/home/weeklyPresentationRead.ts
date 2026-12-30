import { readLearnerJson, subscribeLearnerReadInvalidation } from '@/api/learnerRead';
import { createCachedResource } from '@/api/cachedRequest';
import { validateWeeklyLearning } from '@/api/weeklyLearningContract';
import type { WeeklyLearningDetail, WeeklyLearningResponse } from '@/api/weeklyLearning';
import type { WeeklyLearningResource } from '@/hooks/useWeeklyLearning';

let instance = 0;
const snapshots = createCachedResource<WeeklyLearningDetail>('weekly-presentation', async key => {
  const [, kind, id, moduleId, preferCurrent, weekId] = JSON.parse(key) as [string, string, string, string | null, boolean, string | null];
  const query = new URLSearchParams({ preferCurrent: preferCurrent ? '1' : '0' });
  if (moduleId) query.set('moduleId', moduleId);
  if (weekId) query.set('weekId', weekId);
  const raw = await readLearnerJson<WeeklyLearningResponse>(
    `/learner_api/weekly-presentation/${kind}/${encodeURIComponent(id)}/?${query}`, { revalidate: true, ttlMs: 0 });
  return { ...validateWeeklyLearning(raw, true), id };
});
subscribeLearnerReadInvalidation(() => snapshots.invalidate());

/** The weekly page revalidates policy on entry and every week/module change.
 * Activity players and learning records keep their existing readers. */
export function weeklyPresentationResource(weekId?: string, scope = ''): WeeklyLearningResource {
  const owner = `${++instance}:${scope}`;
  const key = (kind: string, id: string, moduleId?: string | null, preferCurrent = true) =>
    JSON.stringify([owner, kind, id, moduleId || null, weekId ? false : preferCurrent, weekId || null]);
  return {
    fetch: (kind, id, options = {}) => snapshots.read(key(kind, id, options.moduleId, options.preferCurrent), { revalidate: true }),
    peek: (kind, id, staleForMs = 0, moduleId, _moduleNavigation, preferCurrent = true) =>
      snapshots.peek(key(kind, id, moduleId, preferCurrent), staleForMs),
    primeWeek: () => {},
  };
}

export const weeklyPresentationHome = weeklyPresentationResource();
