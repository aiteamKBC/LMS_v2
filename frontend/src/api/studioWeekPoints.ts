import { readLearnerJson } from './learnerRead';
import type { WebPointPlan } from './webWeekPoints';

// Compatibility name; both editors use the canonical revision and endpoint.
export { authoredWeekPoints as authoredStudioWeekPoints } from './webWeekPoints';

export const readStudioPointPlan = (kind: string, id: string, signal?: AbortSignal, fresh = false) => readLearnerJson<WebPointPlan>(
  `/learner_api/studio/${encodeURIComponent(kind)}/${encodeURIComponent(id)}/points/`, { ttlMs: 0, signal, force: fresh });
