import type { LearnerComponentEntry, LearnerKind } from '@/api/learnerDetail';
import { readLearnerJson } from '@/api/learnerRead';

export interface StudioGuidancePayload {
  id: string; moduleId: string; weekId: string;
  components: LearnerComponentEntry[]; resourceUrls: string[];
}

export async function readStudioGuidance(kind: LearnerKind, id: string, moduleId: string, weekId: string, ids: string[], revalidate = false) {
  const query = new URLSearchParams({ moduleId, weekId });
  [...ids].sort().forEach(value => query.append('componentId', value));
  const data = await readLearnerJson<StudioGuidancePayload>(
    `/learner_api/studio/${kind}/${encodeURIComponent(id)}/guidance/?${query}`, { revalidate },
  );
  if (String(data.id) !== id || data.moduleId !== moduleId || data.weekId !== weekId
      || !Array.isArray(data.resourceUrls) || !Array.isArray(data.components)
      || data.components.length !== ids.length || ids.some(cid => !data.components.some(c => c.componentId === cid && c.moduleId === moduleId && c.weekId === weekId))) {
    throw new Error('The assigned guidance could not be loaded or verified.');
  }
  return data;
}
