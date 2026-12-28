import type { JourneyComponent } from './learnerJourney';
import { groupPointActivities } from './pointActivities';

/** Allocated curriculum hours only. Media length and time spent are separate. */
export function allocatedActivityHours(value: number | null | undefined): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : null;
}

type PlannedActivity = Pick<JourneyComponent, 'type' | 'expectedOtjh' | 'optionalVideo'>;

type SubjectActivity = {
  legacy?: { planned_hours_mapped: boolean; planned: number };
  native?: PlannedActivity;
};

export function subjectActivityHours(entry: SubjectActivity): number | null {
  return allocatedActivityHours(entry.legacy
    ? entry.legacy.planned_hours_mapped ? entry.legacy.planned : null
    : entry.native?.expectedOtjh);
}

export function isOptionalVideo(component: Pick<PlannedActivity, 'type' | 'optionalVideo'>): boolean {
  return component.type?.trim().toLowerCase() === 'video' && component.optionalVideo === true;
}

export function optionalVideoTimePrompt(component: PlannedActivity | null, seconds: number): string | undefined {
  return component && isOptionalVideo(component) && seconds === 0
    ? 'The timer shows zero. Enter your study time or select Timer to finish without recording time.'
    : undefined;
}

export function isRequiredActivity(component: PlannedActivity): boolean {
  return allocatedActivityHours(component.expectedOtjh) != null && !isOptionalVideo(component);
}

export function isRequiredSubjectActivity(entry: SubjectActivity): boolean {
  return entry.legacy ? subjectActivityHours(entry) != null : !!entry.native && isRequiredActivity(entry.native);
}

/** Keep a required point's knowledge check reachable without assigning it hours. */
export function requiredActivityRows(components: readonly JourneyComponent[]): Set<JourneyComponent> {
  const required = new Set(components.filter(isRequiredActivity));
  for (const group of groupPointActivities(components)) {
    if (group.pointNumber === null || !group.activities.some(component => required.has(component))) continue;
    for (const component of group.activities) {
      if (component.isQuiz || component.type?.trim().toLowerCase() === 'quiz') required.add(component);
    }
  }
  return required;
}
