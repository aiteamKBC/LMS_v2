import { describe, expect, it } from 'vitest';
import type { CoachCalendarEvent } from './calendarEvents';
import { coachLearnerTimeline } from './coachLearnerTimeline';
import { isSuppressedCoachMcmBooking } from './coachMcmVisibility';

function review(id: string, fields: Partial<CoachCalendarEvent> = {}): CoachCalendarEvent {
  return {
    id, eventKey: id, learnerId: 'learner-1', source: 'mcr', type: 'coaching',
    title: 'Monthly Coaching Meeting', status: 'not-scheduled', ...fields,
  };
}

describe('coach learner review timeline', () => {
  it('hides only the confirmed duplicate booking for one learner', () => {
    const timeline = coachLearnerTimeline([
      review('review:677:REV-20260915110046361849EDCDC2D1F4F9:1', { learnerId: '677',
        bookingOnly: true, reviewSource: 'unlinked-booking',
        status: 'scheduled', targetDate: '2026-10-16', scheduledDate: '2026-10-27',
        scheduledTime: '12:00', occurrenceNumber: 1 }),
      review('imported-mcm', { learnerId: '677', reviewSource: 'aptem', aptemReviewId: 'source-1',
        status: 'completed', targetDate: '2026-10-29', occurrenceNumber: 1 }),
      review('next-mcm', { learnerId: '677', reviewSource: 'aptem', aptemReviewId: 'source-2',
        status: 'awaiting-signature', targetDate: '2026-11-29', occurrenceNumber: 2 }),
      review('other-booking', { learnerId: '677', bookingOnly: true,
        reviewSource: 'unlinked-booking', status: 'scheduled', occurrenceNumber: 3 }),
    ], '677');

    expect(timeline.mcr.map(item => item.id)).toEqual(['imported-mcm', 'next-mcm', 'other-booking']);
  });

  it('keeps similar booking-only MCMs for other learners', () => {
    const otherBooking = review('review:729:REV-20260911222203147494:1', {
      learnerId: '729', bookingOnly: true, reviewSource: 'unlinked-booking',
      status: 'awaiting-signature', occurrenceNumber: 1,
    });

    expect(isSuppressedCoachMcmBooking(otherBooking)).toBe(false);
    expect(coachLearnerTimeline([otherBooking], '729').mcr.map(item => item.id)).toEqual([otherBooking.eventKey]);
    expect(isSuppressedCoachMcmBooking({ ...otherBooking,
      learnerId: '677', eventKey: 'review:677:REV-20260915110046361849EDCDC2D1F4F9:1',
    })).toBe(true);
    expect(isSuppressedCoachMcmBooking({ ...otherBooking,
      learnerId: '677', eventKey: 'review:677:REV-20260915110046361849EDCDC2D1F4F9:1', bookingOnly: false,
    })).toBe(false);
  });

  it('keeps a December MCM ahead of January when its booked date moves into January', () => {
    const timeline = coachLearnerTimeline([
      review('january', { targetDate: '2027-01-27', occurrenceNumber: 11 }),
      review('december', { targetDate: '2026-12-28', scheduledDate: '2027-01-07', scheduledTime: '11:00',
        status: 'scheduled', occurrenceNumber: 10, reviewAttendance: 'pending' }),
      review('someone-else', { learnerId: 'learner-2', targetDate: '2026-12-20' }),
    ], 'learner-1');

    expect(timeline.mcr.map(item => item.id)).toEqual(['december', 'january']);
    expect(timeline.mcr[0]).toMatchObject({ date: '2027-01-07', plannedDate: '2026-12-28',
      scheduledDate: '2027-01-07', status: 'awaiting-attendance', sequence: 10 });
    expect(timeline.mcr[1]).toMatchObject({ date: '2027-01-27', status: 'planned', sequence: 11 });
  });

  it('uses the learner status rules and separates MCM, progress and other reviews', () => {
    const timeline = coachLearnerTimeline([
      review('mcm-completed', { status: 'completed', targetDate: '2026-11-28' }),
      review('pr-missed', { source: 'progress-review', type: 'review', status: 'scheduled',
        targetDate: '2027-01-20', scheduledDate: '2027-01-21', reviewAttendance: 'missed' }),
      review('other', { source: 'review', type: 'review', status: 'awaiting-signature', targetDate: '2027-02-02' }),
      review('imported-pr', { source: 'review', importedReviewType: 'Progress Review', type: 'review',
        status: 'completed', targetDate: '2027-02-05' }),
    ], 'learner-1');

    expect(timeline.mcr[0].status).toBe('attended');
    expect(timeline['progress-review'][0]).toMatchObject({ status: 'missed', sequence: undefined });
    expect(timeline.review[0].status).toBe('awaiting-signature');
    expect(timeline['progress-review'][1].status).toBe('planned');
  });

  it('does not present an imported planned date as a confirmed booking', () => {
    const timeline = coachLearnerTimeline([
      review('imported-plan', { eventKey: undefined, reviewSource: 'aptem', aptemReviewId: 'source-1',
        importedReviewType: 'Monthly Coaching Meeting', status: 'not-scheduled',
        targetDate: '2027-01-29', scheduledDate: '2027-01-29', scheduledTime: '09:00' }),
    ], 'learner-1');

    expect(timeline.mcr[0]).toMatchObject({ date: '2027-01-29', plannedDate: '2027-01-29',
      scheduledDate: null, scheduledTime: null, status: 'planned' });
  });

  it('displays the verified Aptem MCM appointment on the marker while retaining the original target', () => {
    const events = [
      review('imported-moved', { reviewSource: 'aptem', aptemReviewId: 'source-1', status: 'scheduled',
        sourceStatus: 'scheduled', targetDate: '2026-11-24', scheduledDate: '2026-12-17', scheduledTime: '12:00' }),
      review('completed-between', { status: 'completed', targetDate: '2026-11-27' }),
    ];
    const timeline = coachLearnerTimeline(events, 'learner-1').mcr;
    expect(timeline.map(item => item.id)).toEqual(['imported-moved', 'completed-between']);
    expect(timeline[0]).toMatchObject({ date: '2026-12-17', plannedDate: '2026-11-24',
      scheduledDate: '2026-12-17', scheduledTime: '12:00', appointmentSource: 'aptem' });
  });
});
