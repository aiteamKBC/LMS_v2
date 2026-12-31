import type { CanonicalSelectedWeek } from '@/api/weeklyLearning';
import { allocatedActivityHours, requiredActivityRows } from '@/utils/activityPlan';
import type { StudioPointGroup } from '../learning/model';
import { isStudioNavigationOnly, studioMetadata } from '../week/presentation';

/** Studio display only; cover artwork is not a learner completion action. */
export function requiredWeekProgress(selected: CanonicalSelectedWeek, groups: readonly StudioPointGroup[], posterId?: string) {
  const activities = selected.activities.filter(activity => !isStudioNavigationOnly(activity)
    && !((activity.isQuiz || activity.type.trim().toLowerCase() === 'quiz') && studioMetadata(activity).optionalQuiz === true)
    && activity.id !== posterId && activity.sourceContentType !== 'poster'
    && studioMetadata(activity).weeklyRole !== 'poster');
  const rows = activities.map(activity => ({ ...activity, componentId: activity.id, expectedOtjh: activity.expectedHours }));
  const requiredIds = new Set([...requiredActivityRows(rows)].map(activity => activity.componentId));
  const activityIds = new Set(activities.map(activity => activity.id));
  // Preserve the existing authored Point/case quiz rule when point numbers are absent.
  for (const group of groups) {
    if (group.activities.some(activity => activityIds.has(activity.id) && allocatedActivityHours(activity.expectedHours) != null)) {
      group.activities.filter(activity => activityIds.has(activity.id) && (activity.isQuiz || activity.type.trim().toLowerCase() === 'quiz'))
        .forEach(activity => requiredIds.add(activity.id));
    }
  }
  const required = activities.filter(activity => requiredIds.has(activity.id));
  const total = required.length;
  const completed = required.filter(activity => activity.status === 'completed').length;
  return { requiredIds, total, completed, progress: total ? Math.round(completed / total * 10000) / 100 : 0 };
}
