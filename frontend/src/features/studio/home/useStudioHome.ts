import { useEffect, useMemo } from 'react';
import { useParams } from 'react-router-dom';
import { useWeeklyLearning } from '@/hooks/useWeeklyLearning';
import { useStudioPointPlan } from '../learning/useStudioPointPlan';
import { useStudioIdentity } from '../learning/useStudioLearning';
import { useStudioReminders } from '../reminders/context';
import { studioHomeResource, studioWeekResource } from './studioHomeRead';
import { useStudioCoaching } from '../coaching/context';

export function useStudioHome() {
  const identity = useStudioIdentity();
  const { moduleId, weekId } = useParams<{ moduleId?: string; weekId?: string }>();
  const resource = useMemo(() => weekId ? studioWeekResource(weekId) : studioHomeResource, [weekId]);
  const weekly = useWeeklyLearning(identity?.kind ?? null, identity?.id, !!identity,
    moduleId ?? null, true, true, !weekId, resource);
  // Points authorize their own read; they do not depend on the week response.
  const points = useStudioPointPlan(identity?.kind, identity?.id, !!identity);
  const requestReminders = useStudioReminders()?.requestLoad;
  const requestCoaching = useStudioCoaching()?.requestLoad;
  const settled = !!identity && (!weekly.loading || !!weekly.real || !!weekly.loadError) && !points.loading;
  useEffect(() => {
    if (settled) { requestReminders?.(); requestCoaching?.(); }
  }, [settled, requestReminders, requestCoaching]);
  return { identity, weekly, points };
}
