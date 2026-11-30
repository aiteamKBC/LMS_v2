import { describe, expect, it } from 'vitest';
import type { CoachCalendarEvent } from './calendarEvents';
import { coachLearnerTimeline } from './coachLearnerTimeline';

function review(id: string, fields: Partial<CoachCalendarEvent> = {}): CoachCalendarEvent {
  return {
    id, eventKey: id, learnerId: 'learner-1', source: 'mcr', type: 'coaching',
    title: 'Monthly Coaching Meeting', status: 'not-scheduled', ...fields,
  };
}

describe('coach learner review timeline', () => {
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
});
