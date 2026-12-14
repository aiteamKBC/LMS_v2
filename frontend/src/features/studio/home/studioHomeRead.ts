import { createCachedResource } from '@/api/cachedRequest';
import { readLearnerJson, subscribeLearnerReadInvalidation } from '@/api/learnerRead';
import { selectedNavigation, studentWeekId, validateWeeklyLearning } from '@/api/weeklyLearningContract';
import type { WeeklyLearningDetail, WeeklyLearningResponse } from '@/api/weeklyLearning';
import type { LearnerKind } from '@/api/learnerDetail';
import type { WeeklyLearningResource } from '@/hooks/useWeeklyLearning';

const keyFor = (kind: LearnerKind, id: string, moduleId?: string | null, preferCurrent = true, weekId?: string) =>
  JSON.stringify([kind, id, moduleId || null, weekId ? false : preferCurrent, weekId || null]);

const home = createCachedResource<WeeklyLearningDetail>('studio-home-weekly', async key => {
  const [kind, id, moduleId, preferCurrent, weekId] = JSON.parse(key) as [LearnerKind, string, string | null, boolean, string | null];
  const query = new URLSearchParams({ preferCurrent: preferCurrent ? '1' : '0' });
  if (moduleId) query.set('moduleId', moduleId);
  if (weekId) query.set('weekId', weekId);
  const raw = await readLearnerJson<WeeklyLearningResponse>(
    `/learner_api/studio/${kind}/${encodeURIComponent(id)}/home/?${query}`,
  );
  return { ...validateWeeklyLearning(raw, true), id };
});

// Use the existing mutation/account boundaries, without priming or changing
// the legacy weekly caches used by Tab, Point, Week and historical views.
subscribeLearnerReadInvalidation(() => home.invalidate());

export const fetchStudioHome: WeeklyLearningResource['fetch'] = (kind, id, options = {}) =>
  readWeek(kind, id, options);

async function readWeek(kind: LearnerKind, id: string, options: Parameters<WeeklyLearningResource['fetch']>[2] = {}, weekId?: string) {
  const key = keyFor(kind, id, options.moduleId, options.preferCurrent, weekId);
  const data = await home.read(key, { revalidate: options.revalidate });
  const selected = selectedNavigation(data);
  // Reuse the full server response for its exact deep link, only while the
  // current account cache still owns it. Never prime the Tab/detail caches.
  if (selected && home.peek(key) === data) {
    const exact = keyFor(kind, id, selected.moduleId, false, studentWeekId(selected));
    if (exact !== key && !home.peek(exact)) home.prime(exact, data);
  }
  return data;
}

export function studioWeekResource(weekId: string): WeeklyLearningResource {
  return {
    fetch: (kind, id, options) => readWeek(kind, id, options, weekId),
    peek: (kind, id, staleForMs = 0, moduleId, _moduleNavigation, preferCurrent = true) =>
      home.peek(keyFor(kind, id, moduleId, preferCurrent, weekId), staleForMs),
    primeWeek: () => {},
  };
}

export const studioHomeResource: WeeklyLearningResource = {
  fetch: fetchStudioHome,
  peek: (kind, id, staleForMs = 0, moduleId, _moduleNavigation, preferCurrent = true) =>
    home.peek(keyFor(kind, id, moduleId, preferCurrent), staleForMs),
  primeWeek: () => {},
};
