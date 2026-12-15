import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { studentWeekId } from '@/api/weeklyLearning';
import type { WebPointPlan } from '@/api/webWeekPoints';
import { studioWeekHref } from '../learning/model';
import { partitionHomeResources } from '../home/weeklyResources';
import { isStudioNavigationOnly, studioMetadata } from '../week/presentation';
import { assignedWeeklyPoster } from '../home/weeklyPoster';
import type { AIAction } from './api';

/** Resolve against today's rendered contract again at click time, never a model URL. */
export function aiDestination(action: AIAction, week: CanonicalWeek, selected: CanonicalSelectedWeek, points: WebPointPlan | null) {
  if (action.moduleId !== week.moduleId || action.weekId !== studentWeekId(week)) return null;
  if (action.kind === 'week') return action.componentId === (week.weekId || studentWeekId(week)) ? studioWeekHref(week) : null;
  const activity = selected.activities.find(a => a.id === action.componentId && !isStudioNavigationOnly(a));
  if (!activity) return null;
  const role = studioMetadata(activity).weeklyRole;
  if (role === 'poster' || role === 'chapter_overview' || activity.sourceContentType === 'poster'
    || assignedWeeklyPoster({ ...selected, activities: [activity] })?.componentId === activity.id) return null;
  if (action.kind === 'activity') return activity.contentAvailable
    ? `${studioWeekHref(week)}?activity=${encodeURIComponent(activity.id)}` : null;
  const partition = partitionHomeResources(week, selected, points);
  const group = [...partition.groups, ...partition.caseStudies].find(g => g.activities.some(a => a.id === activity.id));
  return group?.point ? `${studioWeekHref(week)}#${encodeURIComponent(group.point.id)}` : null;
}
