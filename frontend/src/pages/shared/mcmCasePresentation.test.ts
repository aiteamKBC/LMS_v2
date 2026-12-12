import { describe, expect, it } from 'vitest';
import { isNativeMcmCaseBooking, presentMcmCaseTimeline, revealNativeMcmCaseForm } from './mcmCasePresentation';

const identity = {
  learnerId: 'synthetic-learner',
  nativeEventKey: 'review:synthetic-learner:template:1',
  nativeInstanceId: 'instance-1',
  completedSourceKey: 'imported-review:completed',
  draftSourceKey: 'imported-review:draft',
};

const events = [
  { eventKey: identity.nativeEventKey, learnerId: identity.learnerId, source: 'mcr',
    bookingOnly: true, status: 'awaiting-signature', sequence: 1 },
  { eventKey: identity.completedSourceKey, source: 'mcr', reviewSource: 'aptem',
    status: 'completed', sequence: 1, calendarEventKey: 'booked-event' },
  { eventKey: identity.draftSourceKey, source: 'mcr', reviewSource: 'aptem',
    status: 'not-scheduled', sequence: 2, answers: { draft: 'preserved' } },
  { eventKey: 'imported-review:later', source: 'mcr', reviewSource: 'aptem',
    status: 'not-scheduled', sequence: 3 },
];

describe('one learner MCM presentation', () => {
  it('keeps the original forms and bookings while shifting the display slots', () => {
    const result = presentMcmCaseTimeline(events, identity);

    expect(result.map(event => event.sequence)).toEqual([1, 2, 3, 4]);
    expect(result[0]).toMatchObject({ reviewInstanceId: 'instance-1', hasReviewForm: true,
      status: 'awaiting-signature', bookingOnly: true });
    expect(result[1]).toMatchObject({ status: 'completed', calendarEventKey: 'booked-event' });
    expect(result[2]).toMatchObject({ status: 'not-scheduled', answers: { draft: 'preserved' } });
    expect(presentMcmCaseTimeline(result, identity)).toEqual(result);
  });

  it('leaves an incomplete identity set and other bookings alone', () => {
    const partial = events.slice(1);
    expect(presentMcmCaseTimeline(partial, identity)).toBe(partial);
    expect(isNativeMcmCaseBooking({ ...events[0], learnerId: 'other-learner' }, identity)).toBe(false);
    expect(revealNativeMcmCaseForm({ ...events[0], eventKey: 'other-booking' }, identity))
      .toEqual({ ...events[0], eventKey: 'other-booking' });
    expect(revealNativeMcmCaseForm({ ...events[0], bookingOnly: false }, identity))
      .toMatchObject({ reviewInstanceId: 'instance-1', hasReviewForm: true });
  });
});
