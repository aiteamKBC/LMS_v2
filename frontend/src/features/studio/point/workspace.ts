import type { CanonicalSelectedWeek } from '@/api/weeklyLearning';
import { componentContentKind } from '@/utils/learnerJourney';
import { studioMetadata } from '../week/presentation';

export type PointActivity = CanonicalSelectedWeek['activities'][number];
export type PointTab = 'overview' | 'reading' | 'activities';

/** Only assigned audio in this Point with an explicit link to this physical reading. */
export function readingCompanions(activities: readonly PointActivity[], readingId: string) {
  return activities.filter(activity => !activity.isQuiz && activity.contentAvailable
    && componentContentKind(activity.type) === 'audio' && activity.sourceReadingComponentIds?.includes(readingId));
}

export function pointResources(activities: readonly PointActivity[]) {
  const readings = activities.filter(activity => !activity.isQuiz && componentContentKind(activity.type) === 'reading');
  const guides = readings.filter(activity => studioMetadata(activity).navigationOnly);
  const groups = new Map<string, PointActivity[]>();
  for (const activity of activities) {
    if (readings.includes(activity)) continue;
    // An explicit source role may refine a canonical type. Never infer a role
    // from a title, URL, or the presence of a linked reading alone.
    const role = activity.sourceContentType;
    const label = activity.isQuiz ? 'Knowledge checks and quizzes'
      : role === 'point_narrated' ? 'Narrated lessons'
      : componentContentKind(activity.type) === 'video' ? 'Videos'
      : componentContentKind(activity.type) === 'audio' ? 'Podcasts and audio'
      : componentContentKind(activity.type) === 'reflection' ? 'Reflections'
      : activity.type === 'assignment' || activity.type === 'exercise' ? 'Assignments and exercises'
      : activity.type === 'powerpoint' ? 'Presentations' : 'Other assigned activities';
    const items = groups.get(label) ?? [];
    items.push(activity); groups.set(label, items);
  }
  return { readings, guides, groups: [...groups].map(([title, items]) => ({ title, items })) };
}

export function pointTabHref(base: string, tab: PointTab, activityId?: string) {
  const query = new URLSearchParams();
  if (tab !== 'overview') query.set('tab', tab);
  if (activityId) query.set('resource', activityId);
  return `${base}${query.size ? `?${query}` : ''}`;
}
