import type { CoachCalendarEvent, CoachCalendarStatus } from './calendarEvents';
import { canJoinMeeting, eventIdentity, hasScheduledSlot } from './calendarEvents';
import { isGatewayReviewType, reviewCategory } from '@/lib/reviewCategory';

export type NormalizedReviewStatus =
  | 'not-scheduled'
  | 'scheduled'
  | 'in-progress'
  | 'awaiting-signature'
  | 'completed'
  | 'cancelled';

export interface ReviewActionMatrix {
  schedule: 'Schedule' | 'Reschedule' | null;
  view: true;
  viewForm: boolean;
  presentation: boolean;
  join: boolean;
}

export function isImportedPersonalSupportPlan(event: {
  reviewSource?: string | null; aptemReviewId?: string | null; importedReviewType?: string | null;
}) {
  return Boolean((event.reviewSource === 'aptem' || event.aptemReviewId)
    && event.importedReviewType?.trim().toLowerCase() === 'personal support plan');
}

export function hasFormIndependentBooking(event: CoachCalendarEvent): boolean {
  return isImportedPersonalSupportPlan(event) || Boolean((event.reviewSource === 'aptem' || event.aptemReviewId)
    && isGatewayReviewType(event.importedReviewType));
}

export function canRescheduleReconciledReview(event: Pick<CoachCalendarEvent, 'reviewSource' | 'reconciledReview' | 'calendarEventKey' | 'status'> | null | undefined) {
  return Boolean(event?.reviewSource === 'aptem' && event.reconciledReview && event.calendarEventKey && event.status === 'scheduled');
}

/** Normalize source statuses only after both adapters have produced the common event contract. */
export function normalizedReviewStatus(event: CoachCalendarEvent): NormalizedReviewStatus {
  if (event.status === 'completed') return 'completed';
  if (event.status === 'cancelled') return 'cancelled';
  if (event.status === 'awaiting-signature') return 'awaiting-signature';
  if (event.status === 'in-progress') return 'in-progress';
  if (event.status === 'scheduled') return 'scheduled';
  // Confirmed is a booking acknowledgement, never evidence of completion. It
  // is Scheduled only when the common row contains a real date and time.
  if (event.status === 'confirmed') return hasScheduledSlot(event) ? 'scheduled' : 'not-scheduled';
  return 'not-scheduled';
}

export function normalizeResolvedReview(event: CoachCalendarEvent): CoachCalendarEvent {
  return { ...event, status: normalizedReviewStatus(event) as CoachCalendarStatus };
}

/** Stable event/review keys are the only deduplication identity used here. */
export function normalizeResolvedReviews(events: CoachCalendarEvent[]) {
  const byStableId = new Map<string, CoachCalendarEvent>();
  for (const event of events) {
    const key = eventIdentity(event).trim();
    if (key && !byStableId.has(key)) byStableId.set(key, normalizeResolvedReview(event));
  }
  return [...byStableId.values()];
}

export function reviewActionMatrix(event: CoachCalendarEvent): ReviewActionMatrix {
  const status = normalizedReviewStatus(event);
  const formAvailable = Boolean(event.hasReviewForm || event.reviewInstanceId || event.reviewTemplateId);
  const importedActiveReview = Boolean(
    (event.reviewSource === 'aptem' || event.aptemReviewId) && status !== 'completed',
  );
  const imported = Boolean(event.reviewSource === 'aptem' || event.aptemReviewId);
  const bookedNativeMcm = !imported && event.source === 'mcr' && Boolean(event.eventKey)
    && (status === 'scheduled' || status === 'in-progress');
  const supportPlan = isImportedPersonalSupportPlan(event);
  const supportPlanWithoutTeams = supportPlan && status === 'in-progress'
    && !event.meetingLink && !event.graphWebLink;
  const importedSchedulable = imported && (
    (!supportPlan && ['progress-review', 'mcr'].includes(reviewCategory(event))
      && ['not-scheduled', 'scheduled', 'in-progress'].includes(status))
    || (supportPlan && (status === 'not-scheduled' || status === 'scheduled' || supportPlanWithoutTeams))
    || (isGatewayReviewType(event.importedReviewType) && ['not-scheduled', 'scheduled'].includes(status))
  );
  // The server rechecks attendance and ownership before changing any booking.
  const startedBooking = status === 'in-progress' && ['mcr', 'progress-review'].includes(reviewCategory(event))
    && Boolean(event.scheduledDate && event.scheduledTime && (event.meetingLink || event.graphWebLink));
  return {
    // Aptem source dates alone do not identify a local booking to reschedule.
    // The dialog loads the authoritative booking permissions before saving.
    schedule: event.organizerManaged ? null : startedBooking ? 'Reschedule' : imported ? importedSchedulable ? status === 'scheduled' && event.calendarEventKey ? 'Reschedule' : 'Schedule' : null
      : status === 'not-scheduled' ? 'Schedule' : status === 'scheduled' ? 'Reschedule' : null,
    view: true,
    // Imported reviews remain reachable through local progress and signature
    // stages even when the Aptem source still has summary metadata only.
    viewForm: formAvailable || importedActiveReview || bookedNativeMcm,
    presentation: Boolean(event.enrolmentId),
    join: canJoinMeeting({ ...event, status }),
  };
}
