import type { LearnerCalendarEvent, LearnerCalendarResponse } from '@/api/learnerCalendar';
import { coachingOverview, type CoachingSessionState } from '@/pages/learner/monthly-coaching/coachingOverview';
import { isReviewSession } from '@/pages/learner/reviews/useReviewSessions';
import { bookingInstant } from '@/pages/learner/reviews/bookingDates';
import { lectureToday } from '@/pages/learner/attendance/liveLecture';

export const meetingKinds = ['mcr', 'progress-review'] as const;
export type StudioMeetingKind = typeof meetingKinds[number];
export const meetingTitles: Record<StudioMeetingKind, string> = {
  mcr: 'Monthly Coaching Meeting (MCM)', 'progress-review': 'BR · Progress Review',
};
export const meetingKey = (event: LearnerCalendarEvent) => event.calendarEventKey || event.eventKey || event.id;
export interface StudioMeeting extends CoachingSessionState {
  kind: StudioMeetingKind;
  key: string;
  bookingAction: 'schedule' | 'reschedule' | null;
  /** Changing an upcoming booking is separate from recovering a missed meeting. */
  canReschedule?: boolean;
  primaryLabel: string;
  unavailableReason: string;
}

/** Presentation only: canonical attendance and cycle decisions remain in coachingOverview. */
export function studioMeetings(calendar: LearnerCalendarResponse | null | undefined, now: number) {
  const current: Partial<Record<StudioMeetingKind, StudioMeeting>> = {};
  const all: StudioMeeting[] = [];
  for (const kind of meetingKinds) {
    const unique = new Map<string, LearnerCalendarEvent>();
    for (const event of calendar?.events ?? []) {
      if (isReviewSession(event, kind)) unique.set(meetingKey(event), event);
    }
    const overview = coachingOverview([...unique.values()], [], lectureToday(now));
    const mapped = overview.all.map((state): StudioMeeting => {
      const event = state.session;
      const start = event.scheduledDate && event.scheduledTime ? bookingInstant(event.scheduledDate, event.scheduledTime) : NaN;
      const end = event.endsAt ? Date.parse(event.endsAt) : event.durationMinutes > 0 ? start + event.durationMinutes * 60_000 : NaN;
      const ended = Number.isFinite(end) && now >= end;
      const canBook = ['scheduled', 'not-scheduled'].includes(event.status) && !event.changeClosed;
      const hasCoach = calendar?.currentCoach ? Boolean(calendar.currentCoach.email) : Boolean(event.coachEmail);
      const candidate = state.action === 'schedule' || state.action === 'reschedule' ? state.action : null;
      // Never rebook an occurrence before its known end, even if stale attendance says missed.
      const bookingAction = candidate && canBook && hasCoach && (candidate !== 'reschedule' || !Number.isFinite(end) || ended) ? candidate : null;
      const joinUrl = state.action === 'join' && !ended ? state.joinUrl : null;
      // Tab View exposes this as a secondary action, preserving View/Join.
      // The existing booking identifies its coach; current assignment may be absent.
      const canReschedule = state.booked && event.status === 'scheduled' && canBook
        && !event.organizerManaged && (state.action === 'prepare' || state.action === 'join')
        && Number.isFinite(start) && now < start;
      return { ...state, kind, key: meetingKey(event), bookingAction, canReschedule, joinUrl,
        primaryLabel: state.statusLabel === 'Completed' ? 'Completed' : bookingAction === 'schedule' ? 'Schedule' : bookingAction === 'reschedule' ? 'Reschedule' : joinUrl ? 'Join Meeting' : 'View Booking',
        unavailableReason: candidate && !hasCoach ? 'No coach is assigned. Contact your learning team.' : candidate && !canBook ? 'Booking is not available for this occurrence. Contact your coach.' : '',
      };
    });
    all.push(...mapped);
    const selected = overview.current || overview.past[0];
    if (selected) current[kind] = mapped.find(item => item.key === meetingKey(selected.session));
  }
  return { all, current };
}

/** PR owns its source selection; do not merge its imported history with calendar copies. */
export function combineMeetingSources(calendar: LearnerCalendarResponse | null, reviews: LearnerCalendarResponse | null): LearnerCalendarResponse | null {
  const base = calendar || reviews;
  if (!base) return null;
  return { ...base, currentCoach: calendar?.currentCoach || reviews?.currentCoach,
    events: [...(calendar?.events ?? []).filter(event => !isReviewSession(event, 'progress-review')),
      ...(reviews?.events ?? []).filter(event => isReviewSession(event, 'progress-review'))],
  };
}
