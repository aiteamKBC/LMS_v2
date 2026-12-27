import type { CoachCalendarEvent } from './calendarEvents';
import { parseLocalDate } from './calendarEvents';

export function plannedMonthLabel(event: CoachCalendarEvent) {
  const plannedDate = event.reviewSource === 'aptem'
    ? (event as CoachCalendarEvent & { sourcePlannedDate?: string | null }).sourcePlannedDate
    : event.targetDate;
  const date = parseLocalDate(plannedDate);
  return date ? new Intl.DateTimeFormat('en-GB', { month: 'long', year: 'numeric' }).format(date) : '--';
}
