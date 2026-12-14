import type { CanonicalSelectedWeek, CanonicalWeek } from '@/api/weeklyLearning';
import type { UpcomingEvent } from '@/api/learnerOverview';

export type StudioContinueState = {
  label: string;
  message: string;
};

export function studioContinueState(week: CanonicalWeek): StudioContinueState {
  if (week.totalActivities < 1) {
    return { label: 'Open week overview', message: 'Your week is ready for assigned learning.' };
  }
  if (week.completedActivities >= week.totalActivities) {
    return { label: 'Review completed week', message: 'You have completed every assigned activity.' };
  }
  if (week.completedActivities > 0 || week.progress > 0) {
    return { label: 'Continue learning', message: 'Pick up your current week from its overview.' };
  }
  return { label: 'Start learning', message: 'Begin with your current Week Overview.' };
}

const resourceTypes = new Map([
  ['reading', 'Reading'],
  ['podcast', 'Podcast'],
  ['audio', 'Audio'],
]);

export type StudioHomeResource = CanonicalSelectedWeek['activities'][number] & { typeLabel: string };

export function studioHomeResources(selected: CanonicalSelectedWeek): StudioHomeResource[] {
  return selected.activities.flatMap(activity => {
    const typeLabel = resourceTypes.get(activity.type.trim().toLowerCase());
    return typeLabel && activity.contentAvailable ? [{ ...activity, typeLabel }] : [];
  });
}

export function studioUpcomingType(event: UpcomingEvent): string {
  return event.type === 'session' ? 'Learning session'
    : event.type === 'assignment' ? 'Assignment deadline'
      : event.booked === false ? 'Review to be booked' : 'Progress review';
}

export function formatStudioUpcomingDate(value: string): string {
  const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(value);
  const parsed = new Date(dateOnly ? `${value}T12:00:00Z` : value);
  if (Number.isNaN(parsed.valueOf())) return value;
  return new Intl.DateTimeFormat('en-GB', {
    day: 'numeric',
    month: 'short',
    ...(dateOnly ? {} : { hour: '2-digit', minute: '2-digit' }),
    timeZone: 'Europe/London',
  }).format(parsed);
}
