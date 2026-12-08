import { describe, expect, it } from 'vitest';
import type { LearnerCalendarEvent } from '@/api/learnerCalendar';
import { presentReview } from './reviewPresentation';

const review = (overrides: Partial<LearnerCalendarEvent> = {}): LearnerCalendarEvent => ({
  id: 'imported-review:42', eventKey: 'imported-review:42', title: 'Progress Review 1',
  source: 'progress-review', type: 'review', sequence: 1, reviewSource: 'aptem', status: 'scheduled',
  date: '2026-12-16', targetDate: '2026-12-16', scheduledDate: '2026-12-16', scheduledTime: '10:00',
  durationMinutes: 60, coachName: 'Synthetic Coach', coachEmail: 'coach@example.test',
  meetingLink: 'https://teams.microsoft.com/meet/example', meetingProvider: 'Microsoft Teams', notes: '',
  importedReview: { id: '42', aptemReviewId: '42', name: 'Progress Review 1', type: 'Progress Review',
    reviewerName: 'Synthetic Coach', plannedDate: '2026-12-08', plannedTime: '12:00', completedDate: null,
    status: 'scheduled', extractionStatus: 'partial', detailsAvailable: false, sections: [] }, ...overrides,
});

describe('Aptem schedule presentation preserves LMS booking behavior', () => {
  it.each(['participant', 'employer'] as const)('shows the source appointment without creating a booking for %s', viewer => {
    const row = review();
    const before = structuredClone(row);
    expect(presentReview(row, undefined, '2026-12-08', undefined, viewer)).toMatchObject({
      label: 'Scheduled', date: '2026-12-08', sourceScheduled: true,
      booked: false, canReschedule: false, joinUrl: null, action: viewer === 'participant' ? 'schedule' : 'view',
    });
    expect(row).toEqual(before);
  });

  it('keeps a confirmed local appointment ahead of the source date', () => {
    const row = review({ calendarEventKey: 'calendar:42', scheduledDate: '2026-12-10', scheduledTime: '15:00' });
    expect(presentReview(row, undefined, '2026-12-08')).toMatchObject({
      label: 'Scheduled', date: '2026-12-10', sourceScheduled: false, booked: true, canReschedule: true,
    });
  });

  it('keeps an unscheduled source as a booking reminder', () => {
    const row = review({ status: 'not-scheduled', scheduledDate: null,
      importedReview: { ...review().importedReview!, status: 'not-scheduled', plannedTime: null } });
    expect(presentReview(row, undefined, '2026-12-08')).toMatchObject({
      label: 'Not scheduled', sourceScheduled: false, booked: false, action: 'schedule', joinUrl: null,
    });
  });

  it.each(['in-progress', 'awaiting-signature', 'completed', 'cancelled'])('does not promote a locally resolved %s review to scheduled', status => {
    const row = review({ status, effectiveLmsStatus: status });
    expect(presentReview(row, undefined, '2026-12-08')).toMatchObject({ status, sourceScheduled: false, action: 'view' });
  });
});
