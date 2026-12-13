import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import { componentContentKind } from '@/utils/learnerJourney';
import { allocatedActivityHours } from '@/utils/activityPlan';
import type { StudioPointGroup } from '../learning/model';
import { isStudioNavigationOnly, pointTopicTitle } from '../week/presentation';

export type ActivityType = 'video' | 'podcast' | 'narrated' | 'reading' | 'slides' | 'quiz' | 'reflection' | 'other';
export type CanonicalActivity = CanonicalSelectedWeek['activities'][number];
export type Activity = { id: string; title: string; type: ActivityType; minutes: number | null;
  canonical: CanonicalActivity; quizId?: number | null; readingKind: string };
export type Point = { id: string; number: number | null; title: string; activities: Activity[]; group: StudioPointGroup };

/** Authored narration or an explicit reading link; never classify by title. */
export function isReadingRoomAudio(activity: Activity) {
  return !isStudioNavigationOnly(activity.canonical) && componentContentKind(activity.canonical.type) === 'audio' && !activity.canonical.isQuiz
    && (activity.canonical.sourceContentType === 'point_narrated'
      || Boolean(activity.canonical.sourceReadingComponentIds?.length)
      || Boolean(activity.canonical.additionalPointReadingRoomIds?.length));
}

/** Presentation projection only: no invented progress, duration, or educational text. */
export function referenceActivity(canonical: CanonicalActivity): Activity {
  const kind = componentContentKind(canonical.type);
  // A draft/unlinked quiz is still a quiz. Availability remains the canonical
  // resolver's decision; presentation must never publish or enable it.
  const type: ActivityType = canonical.isQuiz || canonical.type.trim().toLowerCase() === 'quiz' ? 'quiz'
    : kind === 'audio' && canonical.sourceContentType === 'point_narrated' ? 'narrated'
    : kind === 'audio' ? 'podcast' : kind === 'video' || kind === 'reading' || kind === 'slides' || kind === 'reflection' ? kind : 'other';
  const allocated = allocatedActivityHours(canonical.expectedHours);
  const duration = type === 'quiz' ? canonical.quizDuration == null ? null
    : canonical.quizTimeUnit === 'hours' ? canonical.quizDuration * 60 : canonical.quizTimeUnit === 'seconds' ? canonical.quizDuration / 60 : canonical.quizDuration
    : kind === 'video' || kind === 'audio' ? canonical.durationMinutes : allocated == null ? null : allocated * 60;
  return { id: canonical.id, title: canonical.title, type, canonical, quizId: canonical.quizId,
    minutes: duration != null && duration > 0 ? duration : null,
    readingKind: type === 'reading' ? 'Assigned reading' : type === 'slides' ? 'PowerPoint presentation' : 'Assigned activity' };
}

export function referencePoint(group: StudioPointGroup, index: number): Point {
  const numbers = [...new Set([...group.activities, ...(group.guidance ?? [])].map(a => a.pointNumber).filter((n): n is number => Number.isInteger(n) && Number(n) > 0))];
  return { id: group.point?.id ?? `ungrouped-case-${index}`, number: numbers.length === 1 ? numbers[0] : null,
    title: pointTopicTitle(group) || group.activities[0]?.title || 'Assigned activities',
    activities: group.activities.filter(activity => !isStudioNavigationOnly(activity)).map(referenceActivity), group };
}

export function weekMatches(week: CanonicalWeek | null, moduleId?: string, weekId?: string) {
  return !weekId || !!week && week.moduleId === moduleId
    && [week.id, `${week.kind === 'reading-week' ? 'reading' : 'slot'}:${week.moduleId}:${week.slotNumber}`].includes(weekId);
}
