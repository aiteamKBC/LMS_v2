import { useMemo } from 'react';
import type { LearnerKind } from '@/api/learnerDetail';
import { weeklyPresentationResource } from '@/features/studio/home/weeklyPresentationRead';
import { useWeeklyLearning } from './useWeeklyLearning';

/** Separate presentation cache for each mounted module/week selection. */
export function useWeeklyLearningPresentation(kind: LearnerKind, id: string, moduleId?: string | null,
  active = true, preferCurrent = true, weekId?: string | null, enabled = true) {
  const resource = useMemo(() => weeklyPresentationResource(weekId || undefined, 'dashboard', true), [weekId]);
  return useWeeklyLearning(kind, id, enabled, moduleId, active, true, preferCurrent, resource, weekId || undefined);
}
