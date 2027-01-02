import type { LearnerCalendarEvent, LearnerReviewDefinition } from '@/api/learnerCalendar';
import type { MeetingAttendance } from '@/api/meetingAttendance';
import { reviewDisplayTitle } from '@/lib/reviewDisplay';
import { featuredSession, meetingJoinUrl, meetingStatus } from '../reviews/featuredSession';
import { reviewAttendanceResult } from '@/lib/reviewAttendance';
import { isImportedGatewayReview } from '../reviews/meetingBooking';

export type ReviewFilter = 'all' | 'upcoming' | 'past';
export type ReviewDefinitions = Readonly<Record<string, LearnerReviewDefinition | null>>;
export interface ReviewPresentation {
  session: LearnerCalendarEvent;
  attendance?: MeetingAttendance;
  status: string;
  date: string | null;
  booked: boolean;
  sourceScheduled: boolean;
  isToday: boolean;
  past: boolean;
  needsAttention: boolean;
  label: string;
  description: string;
  action: 'schedule' | 'join' | 'sign' | 'view';
  joinUrl: string | null;
  canReschedule: boolean;
}

/**
 * The vocabulary the review detail header already shows for every review
 * (``statusLabel`` in progress-reviews/page.tsx). An imported row stays read-only,
 * but naming where its data came from instead of what state it is in contradicted
 * both that header and the programme timeline.
 */
const importedStatusLabels: Readonly<Record<string, string>> = {
  'not-scheduled': 'Not scheduled', planned: 'Not scheduled', scheduled: 'Scheduled', 'in-progress': 'In progress',
  'awaiting-signature': 'Awaiting signatures', completed: 'Completed', cancelled: 'Cancelled',
};

export const isAptemReview = (session: LearnerCalendarEvent) => session.reviewSource === 'aptem' || Boolean(session.importedReview);
export const isAptemProgressReview = (session: LearnerCalendarEvent) => Boolean(session.importedReview
  && ['progress review', 'progress review (+ skills radar)'].includes(session.importedReview.type.trim().toLowerCase()));

/** The original Aptem plan stays separate from its later scheduled appointment. */
export function reviewTargetDate(session: LearnerCalendarEvent): string | null {
  if (isAptemProgressReview(session)) return session.importedReview?.targetDate || null;
  return session.targetDate || null;
}

/** Display state only. Keep the original event for all existing action handlers. */
export function presentReview(session: LearnerCalendarEvent, attendance: MeetingAttendance | undefined, today: string, definition?: LearnerReviewDefinition | null, viewerRole: 'participant' | 'employer' = 'participant'): ReviewPresentation {
  const storedStatus = meetingStatus(session);
  const bookingStatus = (attendance?.status || session.bookingStatus || storedStatus).trim().toLowerCase().replace(/[ _]+/g, '-');
  const submittedStatus = definition?.instance?.status;
  // apply_imported_state already resolves source completion, the local form and
  // booking. A separate calendar/attendance copy must not demote that lifecycle.
  const effectiveStatus = isAptemReview(session) ? session.effectiveLmsStatus?.trim().toLowerCase().replace(/[ _]+/g, '-') : undefined;
  const cancelled = effectiveStatus ? effectiveStatus === 'cancelled'
    : storedStatus === 'cancelled' || ['cancelled', 'deleted', 'superseded'].includes(bookingStatus);
  const status = effectiveStatus || (cancelled ? 'cancelled' : ['awaiting-signature', 'completed'].includes(submittedStatus || '') ? submittedStatus!
    : ['awaiting-signature', 'completed'].includes(storedStatus) ? storedStatus : bookingStatus);
  const scheduledDate = attendance ? attendance.date : session.scheduledDate;
  // Aptem's planned date is not a local appointment. A durable key distinguishes
  // rescheduling from a first booking; completed source history stays read-only.
  const imported = session.importedReview;
  const importedStatus = imported?.status.trim().toLowerCase().replace(/[ _]+/g, '-');
  const importedProgressReview = isAptemProgressReview(session);
  const importedGateway = isImportedGatewayReview(session);
  const learnerBookableType = importedProgressReview || importedGateway;
  const hasLocalBooking = Boolean(session.calendarEventKey || attendance?.calendarEventKey);
  const sourceScheduled = Boolean(imported && !hasLocalBooking && !imported.completedDate
    && status === 'scheduled' && importedStatus === 'scheduled');
  const date = (sourceScheduled ? imported?.plannedDate : null) || scheduledDate || session.targetDate || session.date || null;
  const retryGateway = importedGateway && session.bookingReserved && ['pending', 'failed'].includes(session.syncState || '');
  const canBookImported = learnerBookableType && imported
    && (!hasLocalBooking || retryGateway) && !imported.completedDate
    && (!importedGateway || (!session.organizerManaged && imported.modernVisibility !== 'absent'))
    && !attendance?.attendanceConfirmed && ['not-scheduled', 'scheduled'].includes(storedStatus)
    && ![status, storedStatus, bookingStatus, submittedStatus, importedStatus, session.sourceStatus]
      .some(value => ['completed', 'awaiting-signature', 'in-progress', 'cancelled', 'deleted', 'superseded']
        .includes((value || '').trim().toLowerCase().replace(/[ _]+/g, '-')));
  const importedBooking = Boolean(imported && (session.calendarEventKey || attendance?.calendarEventKey)
    && !imported.completedDate && !['completed', 'awaiting-signature', 'cancelled'].includes(importedStatus || '')
    && (importedGateway ? session.syncState === 'synced'
      : ['progress review', 'progress review (+ skills radar)', 'personal support plan'].includes(imported.type.trim().toLowerCase())));
  const booked = (!imported || importedBooking) && Boolean(scheduledDate) && ['scheduled', 'in-progress'].includes(status)
    && !['not-scheduled', 'planned', 'failed', 'unknown'].includes(bookingStatus);
  const isToday = booked && scheduledDate === today;
  const joinUrl = booked ? meetingJoinUrl({ ...session, meetingLink: attendance ? attendance.meetingLink : session.meetingLink }) : null;
  const base = { session, attendance, status, date, booked, sourceScheduled, isToday, joinUrl,
    // A coach-booked PSP can be joined here; learner booking remains limited to PR.
    canReschedule: !session.organizerManaged && booked && (!imported || learnerBookableType)
      && (!importedGateway || imported?.modernVisibility !== 'absent') && status === 'scheduled' && !attendance?.attendanceConfirmed
      && ![storedStatus, submittedStatus, session.bookingStatus, importedStatus].includes('in-progress') };
  const result = (label: string, description: string, action: ReviewPresentation['action'], past = false, needsAttention = false): ReviewPresentation =>
    ({ ...base, label, description, action, past, needsAttention });
  // importedReview is source data for future occurrences too; its presence is
  // not evidence that the review has happened or that a form is initialized.
  const importedPending = Boolean(imported && !imported.completedDate
    && ['not-scheduled', 'planned', 'scheduled', 'in-progress'].includes(status));

  if (cancelled) return result('Cancelled', 'This review was cancelled. Its record is still available.', 'view', true);
  if (viewerRole === 'employer') {
    const signature = definition?.signatures.employer;
    const required = signature?.required ?? session.employerSignatureRequired;
    const signed = signature?.signed ?? session.employerSigned;
    if (['awaiting-signature', 'completed'].includes(status) && required && !signed) {
      return result('Your signature is needed', 'Read the review and agreed next steps, then sign as employer.', 'sign', true, true);
    }
    if (signed) return result('Your signature is saved', 'Your employer signature is saved. You can read the review and check the other signatures.', 'view', true);
    if (session.importedReview && !session.migratedForm && !booked) return result(importedStatusLabels[status] || 'Review record', 'Read this saved review and its attachments.', 'view', !importedPending);
    if (['awaiting-signature', 'completed'].includes(status)) return result(status === 'completed' ? 'Completed' : 'Waiting for signatures', 'Read the review and check its signature status.', 'view', true);
    if (booked) return result(isToday ? 'Today' : status === 'in-progress' ? 'In progress' : 'Scheduled', 'Review the learner’s progress and agreed next steps.', isToday && joinUrl ? 'join' : 'view', Boolean(date && date < today));
    return result(['not-scheduled', 'planned'].includes(status) ? 'Not scheduled' : 'In preparation', 'The coach is preparing this review. You can read the available details and answer any employer questions.', 'view');
  }
  if (canBookImported) return result(sourceScheduled ? 'Scheduled' : 'Not scheduled', retryGateway
    ? 'Your meeting is saved in the LMS. Reopen the booking to retry Microsoft calendar sync.'
    : sourceScheduled
    ? 'Your review is scheduled in Aptem. Book here only if you need an LMS meeting.'
    : 'Choose a date and time with your coach. The target date is not a confirmed appointment.', 'schedule', false, Boolean(date && date < today));
  const migratedSigning = session.migratedForm && status === 'awaiting-signature';
  if (session.importedReview && !booked && !migratedSigning) return result(importedStatusLabels[status] || 'Review record', 'You can read this saved review and its attachments.', 'view', !importedPending);
  if (['awaiting-signature', 'completed'].includes(status)) {
    // Match the existing detail form's signature eligibility. A calendar status
    // alone cannot establish whose signature is required by a Curriculum form.
    const instanceBacked = Boolean(session.migratedForm || session.reviewTemplateId || session.reviewInstanceId);
    const submitted = session.migratedForm ? submittedStatus === 'awaiting-signature' && status === submittedStatus
      : ['awaiting-signature', 'completed'].includes(submittedStatus || '');
    const learnerNeedsToSign = instanceBacked
      ? submitted && definition?.signatures.participant?.required && !definition.signatures.participant.signed
      : !session.learnerSigned;
    if (learnerNeedsToSign) return result('Your signature is needed', "Read your coach's notes and the agreed next steps, then sign the review.", 'sign', true, true);
    if (definition && submitted) {
      const pending = Object.values(definition.signatures).some(item => item.required && !item.signed);
      if (pending) return result('Waiting for other signatures', definition.signatures.participant?.signed
        ? 'Your signature is saved. No further signature is needed from you.' : 'Other participants still need to sign. No signature is needed from you.', 'view', true);
      if (migratedSigning && definition.progressReviewCompletion?.enabled) {
        return result('Awaiting completion', 'All required signatures are saved.', 'view', true);
      }
    }
    if (status === 'awaiting-signature' && !definition) return result('Check review signatures', 'Open the review to see which signatures are still needed.', 'view', true, true);
    return result(status === 'completed' ? 'Completed' : 'Review available', 'You can read your review and the agreed next steps.', 'view', true);
  }
  const outcome = reviewAttendanceResult(session, attendance);
  if (outcome === 'attended') return result('Attendance recorded', 'Your attendance is saved. Open the review to check the latest notes.', 'view', Boolean(date && date < today));
  if (outcome === 'pending' || outcome === 'unavailable') return result(
    outcome === 'pending' ? 'Awaiting attendance report' : 'Attendance unavailable',
    outcome === 'pending' ? 'The meeting has ended. Waiting for its attendance report.' : 'Attendance could not be checked. Please try again later.',
    'view', Boolean(date && date < today));
  if (outcome === 'missed') return result(attendance?.absenceReported ? 'Absence reported' : 'Meeting missed', 'Open the meeting options to check your next step with your coach.', 'view', Boolean(date && date < today), true);
  if (booked && date && date < today) return result('Awaiting update', 'Open this review to check its attendance and next steps.', 'view', true, true);
  if (booked) return result(isToday ? 'Today' : status === 'in-progress' ? 'In progress' : 'Scheduled',
    'Have your learning updates and questions ready for your coach.', isToday && joinUrl ? 'join' : 'view');
  if (['not-scheduled', 'planned'].includes(status)) return result('Not scheduled', 'Choose a date and time with your coach. The target date is not a confirmed appointment.', 'schedule', false, Boolean(date && date < today));
  return result('Check review details', 'Open the review to check its current details.', 'view', Boolean(date && date < today));
}

/**
 * Programme order follows the original Aptem target when it is available.
 * A scheduled appointment can move without changing the review's place in the
 * plan; the source appointment still determines the next meeting to attend.
 */
function comparePlannedDate(a: LearnerCalendarEvent, b: LearnerCalendarEvent) {
  const first = reviewTargetDate(a) || a.date || '9999-12-31';
  const second = reviewTargetDate(b) || b.date || '9999-12-31';
  // Reviews that share a planned date and an occurrence keep the order the reader
  // gave them, which already ends in a stable event-key comparison. An id is an
  // opaque booking key, so ranking a tie by it would order the programme on
  // something the learner cannot see.
  return first.localeCompare(second)
    || (a.occurrenceNumber ?? a.sequence) - (b.occurrenceNumber ?? b.sequence);
}

function byPlannedDate(a: ReviewPresentation, b: ReviewPresentation) {
  return comparePlannedDate(a.session, b.session);
}

/** Match the visible Progress Review timeline without changing source booking identities. */
export function progressReviewDisplayOrder(sessions: readonly LearnerCalendarEvent[]): ReadonlyMap<string, number> {
  return new Map([...sessions].sort(comparePlannedDate).map((session, index) => [session.id, index + 1]));
}

export function progressReviewTitle(review?: LearnerCalendarEvent | null, order?: ReadonlyMap<string, number>): string {
  const visibleNumber = review && (review.reviewSource === 'aptem' || review.importedReview) ? order?.get(review.id) : undefined;
  return reviewDisplayTitle(visibleNumber ? { ...review, occurrenceNumber: visibleNumber } : review, 'Progress Review');
}

export function reviewOverview(sessions: readonly LearnerCalendarEvent[], attendance: readonly MeetingAttendance[], today: string, definitions: ReviewDefinitions = {}, viewerRole: 'participant' | 'employer' = 'participant') {
  const all = sessions.map(session => presentReview(session,
    attendance.find(item => item.id === session.id || (session.reviewId && item.id === `imported-review:${session.reviewId}`))
      || attendance.find(item => Boolean(item.calendarEventKey) && item.calendarEventKey === (session.calendarEventKey || session.eventKey)),
    today, definitions[session.eventKey] || definitions[session.id], viewerRole)).sort(byPlannedDate);
  // Reuse the existing featured-meeting ordering; never alter the programme
  // dates, persisted statuses, booking rules or the input event objects.
  const featured = featuredSession(all.filter(item => !item.past)
    .map(item => ({ ...item.session, status: item.status, scheduledDate: item.booked || item.sourceScheduled ? item.date : null,
      scheduledTime: item.attendance?.startTime ?? item.session.scheduledTime })), today);
  const attention = all.filter(item => item.needsAttention);
  const featuredReview = all.find(item => item.session.id === featured?.id);
  const signatureDue = viewerRole === 'participant' ? attention.find(item => item.session.migratedForm && item.action === 'sign') : undefined;
  const nextActionableReview = featuredReview?.isToday ? featuredReview : signatureDue || featuredReview || attention[0] || null;
  // Keep Native's historical-card fallback. Imported history remains selectable
  // in the timeline/list, but it is not a next action when nothing is pending.
  const current = nextActionableReview
    || (viewerRole === 'employer' ? all.filter(item => !isAptemReview(item.session) && item.status !== 'cancelled').at(-1) : null) || null;
  return { all, attention, current, nextActionableReview, upcoming: all.filter(item => !item.past), past: all.filter(item => item.past).reverse() };
}

/** Only carry recognised presentation parameters; identity always comes from the resolved learner. */
export function reviewsListHref(learner: { kind: string; id: string }, params: URLSearchParams, basePath = '/learner/progress-reviews') {
  const next = new URLSearchParams({ kind: learner.kind, learner: learner.id });
  if (params.get('view') === 'all') {
    next.set('view', 'all');
    const filter = params.get('filter');
    if (filter === 'all' || filter === 'upcoming' || filter === 'past') next.set('filter', filter);
    const page = params.get('page');
    if (page && /^\d+$/.test(page) && Number.isSafeInteger(Number(page)) && Number(page) > 0) next.set('page', page);
  }
  return `${basePath}?${next}`;
}
