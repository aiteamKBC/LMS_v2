import { reviewCategory } from '@/lib/reviewCategory';
import { reviewDisplayLabel, reviewDisplayTitle, reviewDisplayTopic } from '@/lib/reviewDisplay';
import { completedReviewTimelineStatus, reviewTimelineStatus } from '@/pages/learner/reviews/reviewTimelineStatus';
import type { TimelineReview } from '@/pages/learner/reviews/ProgrammeReviewTimeline';
import { type CoachCalendarEvent, eventIdentity } from './calendarEvents';
import { isSuppressedCoachMcmBooking } from './coachMcmVisibility';
import { normalizeResolvedReviews } from './resolvedReviewRows';
import { presentMcmCaseTimeline } from '@/pages/shared/mcmCasePresentation';
import { confirmedAptemMcmAppointment } from '@/pages/shared/nextReviewBooking';

export type CoachTimelineCategory = 'mcr' | 'progress-review' | 'review';

export type CoachTimelineItem = TimelineReview & {
  topic: string | null;
  plannedDate: string | null;
  scheduledDate: string | null;
  scheduledTime: string | null;
  appointmentSource: 'lms' | 'aptem' | null;
};

/** Follow the learner timeline's planned order and displayed appointment date. */
export function coachLearnerTimeline(events: CoachCalendarEvent[], learnerId: string): Record<CoachTimelineCategory, CoachTimelineItem[]> {
  const rows = normalizeResolvedReviews(presentMcmCaseTimeline(
    events.filter(event => String(event.learnerId || '') === learnerId),
  ));
  const groups: Record<CoachTimelineCategory, CoachTimelineItem[]> = { mcr: [], 'progress-review': [], review: [] };
  for (const event of rows) {
    const category = reviewCategory(event);
    if (category !== 'mcr' && category !== 'progress-review' && category !== 'review') continue;
    if (isSuppressedCoachMcmBooking(event)) continue;
    // Imported source dates can be a plan without a linked LMS booking.
    const booked = Boolean(event.scheduledDate && event.scheduledTime
      && event.status !== 'not-scheduled'
      && (!(event.reviewSource === 'aptem' || event.aptemReviewId)
        || event.calendarEventKey || event.calendarEventId));
    const aptemAppointment = booked ? null : confirmedAptemMcmAppointment(event);
    const scheduledDate = booked ? event.scheduledDate || null : aptemAppointment?.date || null;
    const scheduledTime = booked ? event.scheduledTime || null : aptemAppointment?.time || null;
    groups[category].push({
      id: eventIdentity(event),
      title: reviewDisplayLabel(event) ? reviewDisplayTitle(event, 'Review', category !== 'mcr') : event.reviewTypeName || event.title,
      topic: reviewDisplayTopic(event),
      date: scheduledDate || event.targetDate || event.scheduledDate || event.date || null,
      status: category === 'mcr' || event.source === 'progress-review'
        ? completedReviewTimelineStatus(event) : reviewTimelineStatus(event),
      sequence: category === 'mcr' ? event.occurrenceNumber ?? event.sequence : undefined,
      plannedDate: event.targetDate || null,
      scheduledDate,
      scheduledTime,
      appointmentSource: booked ? 'lms' : aptemAppointment ? 'aptem' : null,
    });
  }
  for (const category of Object.keys(groups) as CoachTimelineCategory[]) {
    groups[category].sort((a, b) => (a.plannedDate || '9999-12-31').localeCompare(b.plannedDate || '9999-12-31')
      || (a.sequence ?? Number.MAX_SAFE_INTEGER) - (b.sequence ?? Number.MAX_SAFE_INTEGER)
      || (category === 'mcr' ? a.id.localeCompare(b.id) : 0));
  }
  return groups;
}
