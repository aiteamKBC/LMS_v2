import type { ReviewFieldDefinition, ReviewSectionDefinition } from '@/api/reviewInstances';

export type ReviewBookingFamily = 'mcm' | 'progress_review';
export type ReviewBookingRole = 'coach' | 'learner';

export const NEXT_MEETING_QUESTION = 'Please confirm that the next session has been booked through the coaching booking system.';
export const NEXT_MEETING_SEMANTIC_KEY = 'next_review_booking_confirmation';
const NEXT_MCM_DATE_QUESTION = 'The date for the next coaching session is';
export const NEXT_MCM_DELAY_REASON = "Can't book or reschedule the next MCM now? Explain why.";
export const NEXT_REVIEW_DELAY_REASON = "Can't book or reschedule the next Progress Review now? Explain why.";

export function reviewBookingFamily(code: string | null | undefined): ReviewBookingFamily | null {
  if (code === 'mcm' || code === 'aptem_mcm') return 'mcm';
  if (code === 'progress_review' || code === 'aptem_progress_review') return 'progress_review';
  return null;
}

export function isNextMeetingQuestion(field: ReviewFieldDefinition, family: string | null | undefined) {
  return Boolean(reviewBookingFamily(family))
    && (field.fieldType === 'boolean' || field.fieldType === 'boolean_case_block')
    && (field.configuration?.semanticKey === NEXT_MEETING_SEMANTIC_KEY
      || field.title.trim().toLowerCase() === NEXT_MEETING_QUESTION.toLowerCase());
}

export function isNextMcmDateQuestion(field: ReviewFieldDefinition, family: string | null | undefined) {
  return reviewBookingFamily(family) === 'mcm'
    && field.fieldType === 'date'
    && field.title.trim().toLowerCase() === NEXT_MCM_DATE_QUESTION.toLowerCase();
}

/** Present the booking as a status while retaining the original field IDs for saved answers. */
export function withNextReviewBookingLabels(
  sections: ReviewSectionDefinition[], code: string | null | undefined, preserveHistory = false,
) {
  const family = reviewBookingFamily(code);
  if (!family) return sections;
  return sections.map(section => ({ ...section, fields: section.fields
    .filter(field => preserveHistory || !isNextMcmDateQuestion(field, code)).map(field => {
    if (!isNextMeetingQuestion(field, code)) return field;
    const reasonLabel = family === 'mcm' ? NEXT_MCM_DELAY_REASON : NEXT_REVIEW_DELAY_REASON;
    return { ...field, title: 'Next meeting booking', required: false,
      configuration: { ...field.configuration, semanticKey: NEXT_MEETING_SEMANTIC_KEY },
      yesFields: preserveHistory ? field.yesFields : field.yesFields?.filter(child => !isNextMcmDateQuestion(child, code)),
      noFields: field.noFields?.map(child => !preserveHistory && child.title.trim().toLowerCase() === 'why?'
        ? { ...child, title: reasonLabel } : child) };
  }) }));
}

/** Synchronize the hidden legacy answer only after the booking calendar was checked. */
export function answersFromNextReviewBooking(
  answers: Record<string, unknown>, confirmation: ReviewFieldDefinition,
  dateField: ReviewFieldDefinition | undefined, result: NextBookingResult<NextBookingEvent>,
) {
  const booked = confirmedNextMcmBooking(result);
  const nextChoice = booked ? 'yes' : 'no';
  const next = { ...answers };
  next[confirmation.id] = nextChoice;
  const clearChildren = (fields: ReviewFieldDefinition[]) => {
    for (const field of fields) {
      delete next[field.id];
      clearChildren(field.yesFields || []);
      clearChildren(field.noFields || []);
    }
  };
  clearChildren(booked ? confirmation.noFields || [] : confirmation.yesFields || []);
  if (booked && dateField) next[dateField.id] = booked.scheduledDate;
  if (!booked && dateField && !confirmation.yesFields?.some(field => field.id === dateField.id)) delete next[dateField.id];
  return JSON.stringify(next) === JSON.stringify(answers) ? answers : next;
}

export function nextReviewBookingUrl(role: ReviewBookingRole, family: ReviewBookingFamily, currentInstanceId: string) {
  const path = role === 'coach'
    ? family === 'mcm' ? '/coach/monthly-coaching' : '/coach/progress-reviews'
    : family === 'mcm' ? '/learner/monthly-coaching' : '/learner/progress-reviews';
  return `${path}?${new URLSearchParams({ bookNextAfter: currentInstanceId })}`;
}

export interface NextBookingEvent {
  id: string;
  eventKey?: string | null;
  formEventKey?: string | null;
  reviewInstanceId?: string | null;
  reviewTemplateId?: string | null;
  learnerId?: string | number | null;
  reviewTypeCode?: string | null;
  importedReviewType?: string | null;
  source?: string;
  reviewSource?: string | null;
  occurrenceNumber?: number | null;
  sequence?: number | null;
  targetDate?: string | null;
  date?: string | null;
  status: string;
  scheduledDate?: string | null;
  scheduledTime?: string | null;
  bookingStatus?: string | null;
  syncState?: string | null;
  calendarEventKey?: string | null;
  calendarEventId?: string | null;
  meetingLink?: string | null;
  bookingReserved?: boolean;
  bookingOnly?: boolean;
  organizerManaged?: boolean;
  sourceStatus?: string | null;
}

export type NextBookingResult<T> =
  | { kind: 'book'; event: T }
  | { kind: 'booked'; event: T }
  | { kind: 'unavailable'; reason: string };

export function confirmedNextMcmBooking<T extends NextBookingEvent>(result: NextBookingResult<T> | null): T | null {
  return result?.kind === 'booked' && result.event.scheduledDate && result.event.scheduledTime
    ? result.event : null;
}

const dateOf = (event: NextBookingEvent) => event.targetDate || event.date || '';

export function confirmedAptemMcmAppointment(event: NextBookingEvent) {
  // For an active, source-only MCM the calendar adapter emits a time only
  // from Aptem's verified current appointment. A plan date has no such slot.
  if (event.reviewSource !== 'aptem' || event.source !== 'mcr' || event.calendarEventKey || event.calendarEventId
      || !['scheduled', 'in-progress'].includes(event.status)
      || !['scheduled', 'in-progress'].includes(event.sourceStatus || '')) return null;
  return event.scheduledDate && event.scheduledTime ? { date: event.scheduledDate, time: event.scheduledTime } : null;
}

function confirmedLmsMcmAppointment(event: NextBookingEvent) {
  return (event.calendarEventKey || event.calendarEventId) && event.syncState === 'synced'
    && event.bookingReserved !== false && event.scheduledDate && event.scheduledTime
    && ['scheduled', 'in-progress', 'awaiting-signature', 'completed'].includes(event.status)
    ? { date: event.scheduledDate, time: event.scheduledTime } : null;
}

function mcmOrder(event: NextBookingEvent) {
  const slot = confirmedLmsMcmAppointment(event) || confirmedAptemMcmAppointment(event);
  return slot ? `${slot.date}T${slot.time}` : dateOf(event);
}

export type AptemMcmOption<T extends NextBookingEvent> = { event: T; action: 'book' | 'reschedule' };

export function aptemMcmBookingPlan<T extends NextBookingEvent>(events: T[], currentId: string, savedKey: string | null): {
  choices: AptemMcmOption<T>[];
  recommended: T | null;
  result: NextBookingResult<T>;
} {
  const matches = (event: T, key: string) => [event.id, event.eventKey, event.formEventKey].includes(key);
  const current = events.find(event => matches(event, currentId));
  if (!current || !current.learnerId || current.source !== 'mcr' || current.reviewSource !== 'aptem') {
    return { choices: [], recommended: null, result: { kind: 'unavailable', reason: 'This review could not be matched to the booking calendar.' } };
  }
  const sameSeries = events.filter(event => !matches(event, currentId) && event.reviewSource === 'aptem'
    && event.source === 'mcr' && String(event.learnerId) === String(current.learnerId) && !event.bookingOnly);
  const reference = mcmOrder(current);
  const choices: AptemMcmOption<T>[] = [];
  for (const event of sameSeries) {
    if (event.organizerManaged) continue;
    if (confirmedLmsMcmAppointment(event) && ['scheduled', 'in-progress'].includes(event.status)) {
      choices.push({ event, action: 'reschedule' });
    } else if (!event.bookingReserved && ['not-scheduled', 'scheduled', 'in-progress'].includes(event.status)) {
      choices.push({ event, action: 'book' });
    }
  }
  choices.sort((left, right) => mcmOrder(left.event).localeCompare(mcmOrder(right.event)));
  const programmeNumber = (event: T) => event.occurrenceNumber ?? event.sequence;
  const currentNumber = programmeNumber(current);
  const programmeRecommendation = currentNumber != null
    ? choices.filter(({ event }) => programmeNumber(event) > currentNumber)
      .sort((left, right) => programmeNumber(left.event) - programmeNumber(right.event))[0]?.event
    : undefined;
  const recommended = programmeRecommendation ?? choices.find(({ event }) =>
    (currentNumber == null || programmeNumber(event) == null) && reference && mcmOrder(event) > reference)?.event;

  // Continue to show an existing immediate booking on forms saved before
  // manual selection. Only an explicit coach choice can set the saved key.
  const legacy = savedKey ? null : nextReviewBooking(events, currentId);
  const selected = savedKey
    ? sameSeries.find(event => matches(event, savedKey))
    : legacy?.kind === 'booked' && sameSeries.includes(legacy.event) ? legacy.event : undefined;
  if (selected && confirmedLmsMcmAppointment(selected)) {
    return { choices, recommended: recommended ?? null, result: { kind: 'booked', event: selected } };
  }
  const reason = savedKey ? 'The selected meeting has no confirmed LMS booking.'
    : choices.length ? 'Choose a Monthly Coaching Meeting.'
      : 'There are no other eligible Monthly Coaching Meetings for this learner.';
  return { choices, recommended: recommended ?? null, result: { kind: 'unavailable', reason } };
}

/** Select only the immediate next occurrence of the same review for this learner. */
export function nextReviewBooking<T extends NextBookingEvent>(events: T[], currentInstanceId: string): NextBookingResult<T> {
  const current = events.find(event => [event.id, event.eventKey, event.formEventKey, event.reviewInstanceId]
    .some(key => key === currentInstanceId));
  if (!current) return { kind: 'unavailable', reason: 'This review could not be matched to the booking calendar. Refresh the page and try again.' };

  const candidates = events.filter(event => {
    if (event === current || event.source !== current.source) return false;
    if (current.learnerId != null && String(event.learnerId) !== String(current.learnerId)) return false;
    if (current.reviewTemplateId) {
      if (event.reviewTemplateId !== current.reviewTemplateId) return false;
    } else if (current.importedReviewType) {
      if (event.importedReviewType !== current.importedReviewType) return false;
    } else if (current.reviewTypeCode && event.reviewTypeCode !== current.reviewTypeCode) return false;
    if (current.occurrenceNumber != null && event.occurrenceNumber != null) {
      return event.occurrenceNumber > current.occurrenceNumber;
    }
    return Boolean(dateOf(current) && dateOf(event) && dateOf(event) > dateOf(current));
  });
  const useOccurrenceOrder = current.occurrenceNumber != null
    && candidates.every(event => event.occurrenceNumber != null);
  candidates.sort((a, b) => (useOccurrenceOrder
    ? (a.occurrenceNumber ?? 0) - (b.occurrenceNumber ?? 0) : 0)
    || dateOf(a).localeCompare(dateOf(b))
    || (a.occurrenceNumber ?? 0) - (b.occurrenceNumber ?? 0));
  const next = candidates[0];
  if (!next) return { kind: 'unavailable', reason: 'No later meeting of this review type is available to book yet.' };
  const bookingState = next.bookingStatus || next.status;
  const hasBookedTime = Boolean(next.scheduledDate && next.scheduledTime);
  if (next.bookingReserved === true || (next.bookingReserved !== false && hasBookedTime
      && (['scheduled', 'in-progress', 'awaiting-signature', 'completed'].includes(bookingState)
        || ['syncing', 'reconciliation'].includes(next.syncState || '')
        || Boolean(next.calendarEventKey && next.meetingLink)))) {
    return { kind: 'booked', event: next };
  }
  if (next.status === 'not-scheduled' || (next.status === 'scheduled'
      && (next.reviewSource === 'aptem' || next.bookingReserved === false))) {
    return { kind: 'book', event: next };
  }
  return { kind: 'unavailable', reason: 'The next meeting cannot be booked in its current state.' };
}
