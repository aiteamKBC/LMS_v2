import { readLearnerJson } from './learnerRead';
import type { AuthoredWeekPoints, WebPointPlan } from './webWeekPoints';

export async function authoredStudioWeekPoints(moduleId: string, weekId: string, saved?: Pick<AuthoredWeekPoints, 'points' | 'revision' | 'csrfToken'>): Promise<AuthoredWeekPoints> {
  const url = `${import.meta.env.VITE_API_BASE_URL || '/curriculum_api'}/curriculum/modules/${encodeURIComponent(moduleId)}/weeks/${encodeURIComponent(weekId)}/studio-points/`;
  const response = await fetch(url, {
    credentials: 'include', cache: 'no-store', method: saved ? 'PUT' : 'GET',
    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest', ...(saved ? { 'X-CSRFToken': saved.csrfToken } : {}) },
    ...(saved ? { body: JSON.stringify({ points: saved.points, expectedRevision: saved.revision }) } : {}),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Could not load Studio Points.');
  return data;
}

export const studioPointDraftOptions = {
  request: authoredStudioWeekPoints, namespace: 'studio-week-points', event: 'studio-points-updated', label: 'Studio Points', failurePrefix: '',
};

export const readStudioPointPlan = (kind: string, id: string, signal?: AbortSignal, fresh = false) => readLearnerJson<WebPointPlan>(
  `/learner_api/studio/${encodeURIComponent(kind)}/${encodeURIComponent(id)}/points/`, { ttlMs: 0, signal, force: fresh });
