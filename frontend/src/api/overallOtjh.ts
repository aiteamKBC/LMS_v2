import type { LearnerKind } from './learnerDetail';
import { readLearnerJson } from './learnerRead';

export interface OverallOtjh {
  status: 'ready' | 'partial' | 'unavailable';
  actual_hours: number | null;
  known_actual_hours?: number;
  known_actual_seconds?: string;
  programme_actual_hours?: number;
  historical_free_course_hours?: number;
  months: {
    month: string;
    known_actual_seconds: string;
    known_actual_hours: number;
    programme_actual_hours: number;
    historical_free_course_hours: number;
  }[];
}

export async function fetchOverallOtjh(kind: LearnerKind, id: string, signal?: AbortSignal) {
  const data = await readLearnerJson<OverallOtjh>(`/learner_api/overall-otjh/${kind}/${id}/`, {
    signal, ttlMs: 0, revalidate: true,
  });
  if (!data || !['ready', 'partial', 'unavailable'].includes(data.status) || !Array.isArray(data.months)) {
    throw new Error('Could not load overall OTJ hours. Please try again.');
  }
  const knownHours = (value: unknown) => typeof value === 'number' && Number.isFinite(value) && value >= 0;
  if (data.status !== 'unavailable' && (
    !knownHours(data.known_actual_hours) || !knownHours(data.programme_actual_hours)
    || !knownHours(data.historical_free_course_hours)
    || (data.status === 'ready' ? !knownHours(data.actual_hours) : data.actual_hours !== null)
    || data.months.some(month => !/^\d{4}-(0[1-9]|1[0-2])$/.test(month.month)
      || !knownHours(month.known_actual_hours) || !knownHours(month.programme_actual_hours)
      || !knownHours(month.historical_free_course_hours))
  )) {
    throw new Error('The server returned incomplete overall OTJ hours. Please try again.');
  }
  return data;
}
