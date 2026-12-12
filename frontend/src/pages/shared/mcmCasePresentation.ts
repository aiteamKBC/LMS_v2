/** Display one verified legacy MCM alongside its Aptem programme plan.
 * The event keys remain unchanged, so forms, answers and bookings keep their owners.
 */
type McmRow = {
  eventKey?: string;
  source?: string;
  reviewSource?: string | null;
  bookingOnly?: boolean;
  learnerId?: string;
  sequence?: number | null;
  occurrenceNumber?: number | null;
  reviewInstanceId?: string | null;
  hasReviewForm?: boolean;
};

type McmDisplayCase = {
  learnerId: string;
  nativeEventKey: string;
  nativeInstanceId: string;
  completedSourceKey: string;
  draftSourceKey: string;
};

// Scoped to the one learner and the exact Review identities confirmed in the database.
const displayCase: McmDisplayCase = {
  learnerId: '729',
  nativeEventKey: 'review:729:REV-20260911222203147494:1',
  nativeInstanceId: 'REVI-20260921102355655510DCAC23F18A49',
  completedSourceKey: 'imported-review:23065',
  draftSourceKey: 'imported-review:23066',
};

function isNativeMcmCaseEvent(event: McmRow, identity: McmDisplayCase): boolean {
  return event.source === 'mcr'
    && event.eventKey === identity.nativeEventKey
    && (!event.learnerId || String(event.learnerId) === identity.learnerId);
}

export function isNativeMcmCaseBooking(event: McmRow, identity: McmDisplayCase = displayCase): boolean {
  return event.bookingOnly === true && isNativeMcmCaseEvent(event, identity);
}

export function revealNativeMcmCaseForm<T extends McmRow>(event: T, identity: McmDisplayCase = displayCase): T {
  return isNativeMcmCaseEvent(event, identity)
    ? { ...event, reviewInstanceId: identity.nativeInstanceId, hasReviewForm: true }
    : event;
}

/** Input must contain events for one learner only. The result is safe to run again. */
export function presentMcmCaseTimeline<T extends McmRow>(events: T[], identity: McmDisplayCase = displayCase): T[] {
  if (!events.some(event => isNativeMcmCaseBooking(event, identity))
    || !events.some(event => event.eventKey === identity.completedSourceKey && event.reviewSource === 'aptem')
    || !events.some(event => event.eventKey === identity.draftSourceKey && event.reviewSource === 'aptem')) return events;

  const imported = events.filter(event => event.source === 'mcr' && event.reviewSource === 'aptem')
    .sort((a, b) => (a.sequence ?? Number.MAX_SAFE_INTEGER) - (b.sequence ?? Number.MAX_SAFE_INTEGER)
      || (a.eventKey || '').localeCompare(b.eventKey || ''));
  const displayNumbers = new Map(imported.map((event, index) => [event.eventKey || '', index + 2]));
  return events.map(event => {
    if (isNativeMcmCaseBooking(event, identity)) return revealNativeMcmCaseForm(event, identity);
    const number = displayNumbers.get(event.eventKey || '');
    return number == null ? event : { ...event, sequence: number, occurrenceNumber: null };
  });
}
