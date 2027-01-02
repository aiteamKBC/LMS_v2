import { describe, expect, it } from 'vitest';
import type { LearnerCalendarEvent, LearnerReviewDefinition } from '@/api/learnerCalendar';
import { presentReview, progressReviewDisplayOrder, progressReviewTitle, reviewOverview, reviewTargetDate } from './reviewPresentation';

const review = (overrides: Partial<LearnerCalendarEvent> = {}): LearnerCalendarEvent => ({
  id: 'imported-review:42', eventKey: 'imported-review:42', title: 'Progress Review 1',
  source: 'progress-review', type: 'review', sequence: 1, reviewSource: 'aptem', status: 'scheduled',
  date: '2026-12-16', targetDate: '2026-12-16', scheduledDate: '2026-12-16', scheduledTime: '10:00',
  durationMinutes: 60, coachName: 'Synthetic Coach', coachEmail: 'coach@example.test',
  meetingLink: 'https://teams.microsoft.com/meet/example', meetingProvider: 'Microsoft Teams', notes: '',
  importedReview: { id: '42', aptemReviewId: '42', name: 'Progress Review 1', type: 'Progress Review',
    reviewerName: 'Synthetic Coach', plannedDate: '2026-12-08', plannedTime: '12:00', targetDate: '2026-11-25', completedDate: null,
    status: 'scheduled', extractionStatus: 'partial', detailsAvailable: false, sections: [] }, ...overrides,
});

it('uses the visible Progress Review position when Aptem sequences include other review types', () => {
  const first = review({ id: 'imported-review:first', targetDate: '2026-09-11', sequence: 1,
    importedReview: { ...review().importedReview!, targetDate: '2026-09-11' } });
  const current = review({ id: 'imported-review:current', targetDate: '2027-01-12', sequence: 6 });
  const later = review({ id: 'imported-review:later', targetDate: '2027-03-09', sequence: 7,
    importedReview: { ...review().importedReview!, targetDate: '2027-03-09' } });
  const order = progressReviewDisplayOrder([later, current, first]);

  expect(order.get(current.id)).toBe(2);
  expect(progressReviewTitle(current, order)).toBe('Progress Review #2');
  expect(current.sequence).toBe(6);
  expect(progressReviewTitle({ ...current, reviewSource: 'curriculum', importedReview: undefined,
    reviewTypeCode: 'progress_review', occurrenceNumber: 6 }, order)).toBe('Progress Review #6');
});

it('keeps the Aptem target separate from its later appointment when choosing the next review', () => {
  const scheduled = review({ id: 'imported-review:scheduled', targetDate: '2027-01-12',
    importedReview: { ...review().importedReview!, plannedDate: '2027-01-12', plannedTime: '14:00' } });
  const later = review({ id: 'imported-review:later', status: 'not-scheduled', targetDate: '2027-03-09',
    scheduledDate: null, scheduledTime: null,
    importedReview: { ...review().importedReview!, status: 'not-scheduled', plannedDate: '2027-03-09',
      plannedTime: null, targetDate: '2027-03-09' } });
  const overview = reviewOverview([later, scheduled], [], '2026-12-09');

  expect(reviewTargetDate(scheduled)).toBe('2026-11-25');
  expect(overview.all.map(item => item.session.id)).toEqual([scheduled.id, later.id]);
  expect(overview.current?.session.id).toBe(scheduled.id);
  expect(overview.current?.date).toBe('2027-01-12');
});

describe('submitted migrated review signatures', () => {
  const row = review({ migratedForm: true, status: 'awaiting-signature', effectiveLmsStatus: 'awaiting-signature' });
  it('does not guess when the role-specific form is unavailable', () => {
    expect(presentReview(row, undefined, '2026-12-17')).toMatchObject({ label: 'Check review signatures', action: 'view' });
  });

  it.each([[true, true], [false, false]])('does not request a saved or optional learner signature', (required, signed) => {
    const definition = { instance: { status: 'awaiting-signature' }, signatures: {
      participant: { required, signed }, employer: { required: true, signed: false },
    } } as LearnerReviewDefinition;
    expect(presentReview(row, undefined, '2026-12-17', definition)).toMatchObject({ label: 'Waiting for other signatures', action: 'view', needsAttention: false });
  });

  it('shows that a fully signed legacy review is awaiting completion', () => {
    const definition = { instance: { status: 'awaiting-signature' }, signatures: {
      participant: { required: true, signed: true }, employer: { required: true, signed: true },
    }, progressReviewCompletion: { enabled: true, stage: 'awaiting-signatures' } } as LearnerReviewDefinition;
    expect(presentReview(row, undefined, '2026-12-17', definition)).toMatchObject({ label: 'Awaiting completion', action: 'view', needsAttention: false });
  });
});

describe('Aptem schedule presentation preserves LMS booking behavior', () => {
  it('offers Gateway booking to the learner and keeps absent or completed records read-only', () => {
    const gateway = review({ status: 'not-scheduled', scheduledDate: null, scheduledTime: null,
      importedReview: { ...review().importedReview!, type: 'Gateway Review', status: 'not-scheduled' } });
    const date = '2026-12-08';
    expect(presentReview(gateway, undefined, date)).toMatchObject({ action: 'schedule', booked: false });
    expect(presentReview(gateway, undefined, date, undefined, 'employer').action).toBe('view');
    expect(presentReview({ ...gateway, importedReview: { ...gateway.importedReview!, modernVisibility: 'absent' } },
      undefined, date).action).toBe('view');
    expect(presentReview({ ...gateway, status: 'completed', importedReview: { ...gateway.importedReview!, completedDate: date } },
      undefined, date).action).toBe('view');
  });

  it('shows an invitation only after the Gateway booking has synced', () => {
    const gateway = review({ status: 'scheduled', calendarEventKey: 'calendar:42', bookingReserved: true,
      importedReview: { ...review().importedReview!, type: 'Gateway Review' } });
    expect(presentReview({ ...gateway, syncState: 'failed' }, undefined, '2026-12-16'))
      .toMatchObject({ action: 'schedule', booked: false, joinUrl: null });
    expect(presentReview({ ...gateway, syncState: 'synced' }, undefined, '2026-12-16'))
      .toMatchObject({ action: 'join', booked: true, canReschedule: true });
  });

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

  it('shows the linked guest appointment and reserves rescheduling for its organizer', () => {
    const row = review({ organizerManaged: true, calendarEventKey: 'calendar:42' });
    expect(presentReview(row, undefined, '2026-12-08')).toMatchObject({
      booked: true, canReschedule: false, date: row.scheduledDate,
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
