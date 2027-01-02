import type { LearnerKind } from '@/api/learnerDetail';
import type {
  CanonicalSelectedWeek,
  CanonicalWeek,
  WeeklyLearningResponse,
} from '@/api/weeklyLearning';
import { studentWeekId } from '@/api/weeklyLearning';
import { selectedNavigation } from '@/api/weeklyLearningContract';
import type { WebPoint, WebPointPlan } from '@/api/webWeekPoints';
import { webPointGroups } from '@/utils/webPointActivities';
import { isStudioNavigationOnly } from '../week/presentation';

export type StudioActivity = CanonicalSelectedWeek['activities'][number] & {
  componentId: string;
  expectedOtjh: number | null;
  moduleId: string;
  weekId: string | null;
};

export interface StudioPointGroup {
  point: WebPoint | null;
  activities: StudioActivity[];
  guidance?: StudioActivity[];
}

export function studioSelectedWeek(plan: WeeklyLearningResponse | null): CanonicalWeek | null {
  return plan ? selectedNavigation(plan) ?? null : null;
}

/** Display only: authored content numbers may differ from scheduled slot numbers. */
export function studioDisplayWeekNumber(week: Pick<CanonicalWeek, 'title' | 'weekNumber'>): number {
  const authored = Number(week.title.match(/^\s*week\s+(\d+)(?=\s|$|[|:–—-])/i)?.[1]);
  return Number.isSafeInteger(authored) && authored > 0 ? authored : week.weekNumber;
}

export function studioWeekGroups(
  week: CanonicalWeek,
  selected: CanonicalSelectedWeek,
  points: WebPointPlan | null,
): StudioPointGroup[] {
  const activities: StudioActivity[] = selected.activities.map(activity => ({
    ...activity,
    componentId: activity.id,
    expectedOtjh: activity.expectedHours,
    moduleId: week.moduleId,
    weekId: week.weekId ?? null,
  }));
  // The learner endpoint returns a plan for every assigned week. Scope the
  // presentation metadata to the selected canonical week before grouping;
  // otherwise authored empty Points from other weeks appear on this screen.
  const scopedPoints = week.weekId && points?.weeks[week.weekId]
    && points.weeks[week.weekId].moduleId === week.moduleId
    ? { weeks: { [week.weekId]: points.weeks[week.weekId] } }
    : null;
  return webPointGroups(activities, scopedPoints, activity => activity.componentId, true).map(group => ({
    point: group.point,
    activities: group.components.filter(activity => !isStudioNavigationOnly(activity)),
    guidance: group.components.filter(isStudioNavigationOnly),
  })).filter(group => group.activities.length > 0 || (group.point && !group.guidance.length));
}

/** Authored Points only; ungrouped activities are deliberately not fabricated into cards. */
export function studioAuthoredPointGroups(
  week: CanonicalWeek,
  selected: CanonicalSelectedWeek,
  points: WebPointPlan | null,
): StudioPointGroup[] {
  return studioWeekGroups(week, selected, points).filter(group => !!group.point);
}

export function studioUngroupedActivities(
  week: CanonicalWeek,
  selected: CanonicalSelectedWeek,
  points: WebPointPlan | null,
): StudioActivity[] {
  return studioWeekGroups(week, selected, points).find(group => !group.point)?.activities ?? [];
}

export function studioWeekHref(week: CanonicalWeek): string {
  return `${studioBasePath()}/week/${encodeURIComponent(week.moduleId)}/${encodeURIComponent(studentWeekId(week))}`;
}

export function studioPointHref(week: CanonicalWeek, pointId: string): string {
  return `${studioWeekHref(week)}/point/${encodeURIComponent(pointId)}`;
}

export function studioActivityStudioHref(week: CanonicalWeek, activityId: string, pointId?: string): string {
  const base = pointId
    ? `${studioPointHref(week, pointId)}/activity`
    : `${studioWeekHref(week)}/activity`;
  return `${base}/${encodeURIComponent(activityId)}`;
}

/** Preserve the selected learner while navigating inside an admin/staff preview. */
export function studioBasePath(): string {
  if (typeof window === 'undefined') return '/studio';
  const match = window.location.pathname.match(/^\/studio\/(commercial|apprenticeship)\/[1-9]\d*(?=\/|$)/);
  return match?.[0] ?? '/studio';
}

export function studioHomeHref(): string {
  return studioBasePath();
}

export function adjacentStudioPoints(
  groups: readonly StudioPointGroup[],
  pointId: string,
): { previous: StudioPointGroup | null; next: StudioPointGroup | null } {
  const points = groups.filter(group => group.point);
  const index = points.findIndex(group => group.point?.id === pointId);
  if (index < 0) return { previous: null, next: null };
  return { previous: points[index - 1] ?? null, next: points[index + 1] ?? null };
}

export function adjacentStudioWeeks(
  weeks: readonly CanonicalWeek[],
  moduleId: string,
  routeWeekId: string,
): { previous: CanonicalWeek | null; next: CanonicalWeek | null } {
  const moduleWeeks = weeks.filter(week => week.moduleId === moduleId);
  const index = moduleWeeks.findIndex(week => studentWeekId(week) === routeWeekId);
  if (index < 0) return { previous: null, next: null };
  return {
    previous: moduleWeeks[index - 1] ?? null,
    next: moduleWeeks[index + 1] ?? null,
  };
}

export function studioActivityHref(
  kind: LearnerKind,
  learnerId: string,
  activity: CanonicalSelectedWeek['activities'][number],
  weekTitle: string,
): string | null {
  if (!activity.contentAvailable || isStudioNavigationOnly(activity)) return null;
  const scope = `?week=${encodeURIComponent(weekTitle)}`;
  if (activity.isQuiz && activity.quizId != null) {
    return `/learner/quiz/${encodeURIComponent(kind)}/${encodeURIComponent(learnerId)}/${activity.quizId}${scope}`;
  }
  const route = activity.type === 'video' && activity.videoUrl ? 'video' : 'component';
  return `/learner/${route}/${encodeURIComponent(kind)}/${encodeURIComponent(learnerId)}/${encodeURIComponent(activity.id)}${scope}`;
}

export function studioActivityType(type: string, isQuiz: boolean): string {
  if (isQuiz) return 'Quiz';
  return type.replace(/[_-]+/g, ' ').replace(/\b\w/g, letter => letter.toUpperCase());
}

export function formatStudioWeekRange(startDate: string, endDate: string): string {
  const start = new Date(`${startDate}T12:00:00Z`);
  const end = new Date(`${endDate}T12:00:00Z`);
  if (Number.isNaN(start.valueOf()) || Number.isNaN(end.valueOf())) return '';
  const format = (date: Date, includeYear: boolean) => new Intl.DateTimeFormat('en-GB', {
    day: 'numeric',
    month: 'short',
    ...(includeYear ? { year: 'numeric' } : {}),
    timeZone: 'Europe/London',
  }).format(date);
  return `${format(start, start.getUTCFullYear() !== end.getUTCFullYear())} – ${format(end, true)}`;
}

export function studioStatusLabel(status: CanonicalSelectedWeek['activities'][number]['status']): string {
  return status === 'completed' ? 'Completed' : status === 'in-progress' ? 'In progress' : 'Not started';
}
