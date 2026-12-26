import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { ReviewFieldDefinition, ReviewSectionDefinition } from '@/api/reviewInstances';
import { answersFromNextReviewBooking, aptemMcmBookingPlan, confirmedNextMcmBooking, isNextMcmDateQuestion, isNextMeetingQuestion, NEXT_MCM_DELAY_REASON, NEXT_MEETING_QUESTION, NEXT_REVIEW_DELAY_REASON, nextReviewBooking, nextReviewBookingUrl, withNextReviewBookingLabels, type NextBookingEvent } from './nextReviewBooking';
import { NextReviewBookingLink } from './NextReviewBookingLink';
import { NextMcmBookingDetails } from './NextMcmBookingDetails';

const meeting = (id: string, overrides: Partial<NextBookingEvent> = {}): NextBookingEvent => ({
  id, eventKey: id, source: 'progress-review', learnerId: '12', reviewTemplateId: 'PR-TEMPLATE',
  occurrenceNumber: Number(id.slice(-1)), targetDate: `2026-1${id.slice(-1)}-10`,
  status: 'not-scheduled', ...overrides,
});

describe('next review booking action', () => {
  it('shows the MCM delay reason and synchronizes the hidden date with the booking', () => {
    const reason = { id: 'reason', title: 'Why?', fieldType: 'text_multiline', required: true } as ReviewFieldDefinition;
    const confirmation = { id: 'confirmation', title: NEXT_MEETING_QUESTION,
      fieldType: 'boolean_case_block', noFields: [reason] } as ReviewFieldDefinition;
    const date = { id: 'date', title: 'The date for the next coaching session is', fieldType: 'date' } as ReviewFieldDefinition;
    const sections = [{ id: 'close', enabled: true, fields: [confirmation, date] }] as ReviewSectionDefinition[];

    expect(withNextReviewBookingLabels(sections, 'mcm')[0].fields[0].noFields?.[0].title).toBe(NEXT_MCM_DELAY_REASON);
    expect(withNextReviewBookingLabels(sections, 'aptem_mcm')[0].fields[0].noFields?.[0].title).toBe(NEXT_MCM_DELAY_REASON);
    expect(withNextReviewBookingLabels(sections, 'progress_review')[0].fields[0].noFields?.[0].title).toBe(NEXT_REVIEW_DELAY_REASON);
    expect(withNextReviewBookingLabels(sections, 'mcm')[0].fields).toHaveLength(1);
    expect(reason.title).toBe('Why?');

    const pending = { confirmation: 'no', reason: 'Booking will be arranged later', other: 'keep' };
    const booked = { kind: 'booked' as const, event: meeting('review-2', {
      status: 'scheduled', scheduledDate: '2026-12-20', scheduledTime: '10:15',
    }) };
    expect(answersFromNextReviewBooking(pending, confirmation, date, booked)).toEqual({
      confirmation: 'yes', date: '2026-12-20', other: 'keep',
    });
    expect(pending.reason).toBe('Booking will be arranged later');
  });

  it('derives the saved answer and action label from the verified Progress Review booking', () => {
    const reason = { id: 'reason', title: 'Why?', fieldType: 'text_multiline', required: true } as ReviewFieldDefinition;
    const confirmation = { id: 'confirmation', title: NEXT_MEETING_QUESTION,
      fieldType: 'boolean_case_block', required: true, noFields: [reason] } as ReviewFieldDefinition;
    const sections = [{ id: 'close', enabled: true, fields: [confirmation] }] as ReviewSectionDefinition[];
    const display = withNextReviewBookingLabels(sections, 'progress_review')[0].fields[0];
    expect(display.title).toBe('Next meeting booking');
    expect(display.required).toBe(false);
    expect(display.noFields?.[0].title).toBe(NEXT_REVIEW_DELAY_REASON);
    expect(confirmation.title).toBe(NEXT_MEETING_QUESTION);

    const unbooked = { kind: 'book' as const, event: meeting('review-2') };
    const pending = answersFromNextReviewBooking({}, confirmation, undefined, unbooked);
    expect(pending).toEqual({ confirmation: 'no' });
    const booked = { kind: 'booked' as const, event: meeting('review-2', {
      status: 'scheduled', scheduledDate: '2026-12-20', scheduledTime: '10:15',
    }) };
    expect(answersFromNextReviewBooking({ ...pending, reason: 'Deferred' }, confirmation, undefined, booked))
      .toEqual({ confirmation: 'yes' });
    render(<NextMcmBookingDetails family="progress_review" result={booked} loading={false} />);
    expect(screen.getByText(/Next Progress Review booked for/)).toHaveTextContent('20 Dec 2026 at 10:15');
  });

  it('recognises only the matching MCM and Progress Review confirmation field', () => {
    const field = { id: 'confirmation', title: NEXT_MEETING_QUESTION, fieldType: 'boolean', configuration: {} } as ReviewFieldDefinition;
    expect(isNextMeetingQuestion(field, 'mcm')).toBe(true);
    expect(isNextMeetingQuestion({ ...field, fieldType: 'boolean_case_block' }, 'mcm')).toBe(true);
    expect(isNextMeetingQuestion(field, 'progress_review')).toBe(true);
    expect(isNextMeetingQuestion(field, 'aptem_mcm')).toBe(true);
    expect(isNextMeetingQuestion(field, 'aptem_progress_review')).toBe(true);
    expect(isNextMeetingQuestion(field, 'career_review')).toBe(false);
    expect(isNextMeetingQuestion({ ...field, title: 'Other question' }, 'progress_review')).toBe(false);
  });

  it('uses only a confirmed next MCM slot with a date and time', () => {
    const dateField = { id: 'date', title: 'The date for the next coaching session is', fieldType: 'date' } as ReviewFieldDefinition;
    expect(isNextMcmDateQuestion(dateField, 'mcm')).toBe(true);
    expect(isNextMcmDateQuestion(dateField, 'progress_review')).toBe(false);
    const current = meeting('review-1', { source: 'mcr', reviewInstanceId: 'MCM-1' });
    const next = meeting('review-2', { source: 'mcr', bookingReserved: true,
      scheduledDate: '2026-12-10', scheduledTime: '09:30' });
    const booked = nextReviewBooking([current, next], 'MCM-1');
    expect(confirmedNextMcmBooking(booked)).toEqual(next);
    const incomplete = nextReviewBooking([current, { ...next, scheduledTime: null }], 'MCM-1');
    expect(confirmedNextMcmBooking(incomplete)).toBeNull();
    render(<NextMcmBookingDetails result={booked} loading={false} />);
    expect(screen.getByText(/Next MCM booked for/)).toHaveTextContent('10 Dec 2026 at 09:30');
  });

  it('opens booking from the review without navigating away', () => {
    expect(nextReviewBookingUrl('coach', 'progress_review', 'REVI-1')).toBe('/coach/progress-reviews?bookNextAfter=REVI-1');
    expect(nextReviewBookingUrl('learner', 'mcm', 'REVI-1')).toBe('/learner/monthly-coaching?bookNextAfter=REVI-1');
    const onBook = vi.fn();
    render(<NextReviewBookingLink family="progress_review" onBook={onBook} />);
    fireEvent.click(screen.getByRole('button', { name: 'Book next Progress Review' }));
    expect(onBook).toHaveBeenCalledOnce();
    expect(screen.queryByRole('link', { name: /Book next/ })).not.toBeInTheDocument();
  });

  it('offers rescheduling when the next MCM is already booked', () => {
    const onBook = vi.fn();
    render(<NextReviewBookingLink family="mcm" booked onBook={onBook} />);
    expect(screen.getByText(/already booked/)).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Reschedule next Monthly Coaching Meeting' }));
    expect(onBook).toHaveBeenCalledOnce();
  });

  it('chooses the immediate next occurrence for the same learner and template', () => {
    const current = meeting('review-1', { reviewInstanceId: 'REVI-1', status: 'completed' });
    const otherLearner = meeting('review-2', { learnerId: '99' });
    const otherTemplate = meeting('review-2', { reviewTemplateId: 'OTHER' });
    const next = meeting('review-2');
    const later = meeting('review-3');
    expect(nextReviewBooking([later, otherLearner, otherTemplate, next, current], 'REVI-1'))
      .toEqual({ kind: 'book', event: next });
  });

  it('reports an already booked immediate occurrence instead of offering a later one', () => {
    const current = meeting('review-1', { reviewInstanceId: 'REVI-1' });
    const booked = meeting('review-2', { status: 'scheduled', scheduledDate: '2026-12-10', bookingReserved: true });
    expect(nextReviewBooking([current, booked, meeting('review-3')], 'REVI-1'))
      .toEqual({ kind: 'booked', event: booked });
  });

  it('uses the next occurrence number even when target dates are out of order', () => {
    const current = meeting('review-1', { reviewInstanceId: 'REVI-1' });
    const next = meeting('review-2', { targetDate: '2026-12-20' });
    const later = meeting('review-3', { targetDate: '2026-12-01' });
    expect(nextReviewBooking([current, later, next], 'REVI-1')).toEqual({ kind: 'book', event: next });
  });

  it('keeps an unreserved occurrence bookable even if a stale date remains', () => {
    const current = meeting('review-1', { reviewInstanceId: 'REVI-1' });
    const next = meeting('review-2', { scheduledDate: '2026-12-10', scheduledTime: '09:00', bookingReserved: false });
    expect(nextReviewBooking([current, next], 'REVI-1')).toEqual({ kind: 'book', event: next });
  });

  it('does not guess a booking when the current or next occurrence is absent', () => {
    const current = meeting('review-1', { reviewInstanceId: 'REVI-1' });
    expect(nextReviewBooking([current], 'REVI-1').kind).toBe('unavailable');
    expect(nextReviewBooking([current], 'unknown').kind).toBe('unavailable');
  });

  it('offers eligible Aptem MCMs on either side of the current review and follows the saved coach choice', () => {
    const mcm = (id: string, fields: Partial<NextBookingEvent>) => meeting(id, {
      source: 'mcr', reviewSource: 'aptem', occurrenceNumber: null, reviewTemplateId: null, ...fields,
    });
    const current = mcm('mcm-5', { targetDate: '2026-11-24', status: 'scheduled', sourceStatus: 'scheduled',
      scheduledDate: '2026-12-17', scheduledTime: '12:00', bookingReserved: false });
    const earlier = mcm('mcm-4', { targetDate: '2026-10-27' });
    const earlierCompleted = mcm('mcm-6', { targetDate: '2026-11-27', status: 'completed' });
    const first = mcm('mcm-7', { targetDate: '2026-12-24' });
    const later = mcm('mcm-8', { targetDate: '2027-01-23' });
    const anotherLearner = mcm('mcm-9', { targetDate: '2026-12-20', learnerId: '23' });
    const events = [current, earlier, earlierCompleted, later, first, anotherLearner];

    const initial = aptemMcmBookingPlan(events, current.id, null);
    expect(initial.choices.map(({ event }) => event.id)).toEqual([earlier.id, first.id, later.id]);
    expect(initial.recommended).toBe(first);
    expect(aptemMcmBookingPlan([current, earlier], current.id, null).recommended).toBeNull();
    expect(initial.result.kind).toBe('unavailable');

    const selected = { ...later, status: 'in-progress', calendarEventKey: 'appointment', bookingReserved: true,
      syncState: 'synced', scheduledDate: '2027-01-28', scheduledTime: '09:00' };
    const reopened = aptemMcmBookingPlan([...events.filter(event => event !== later), selected], current.id, later.id);
    expect(reopened.choices.map(({ action }) => action)).toEqual(['book', 'book', 'reschedule']);
    expect(confirmedNextMcmBooking(reopened.result)).toEqual(selected);

    const pending = { ...selected, syncState: 'pending' };
    const unconfirmed = aptemMcmBookingPlan([...events.filter(event => event !== later), pending], current.id, later.id);
    expect(confirmedNextMcmBooking(unconfirmed.result)).toBeNull();
  });

  it('recommends the next programme occurrence even when booking dates are out of order', () => {
    const mcm = (id: string, sequence: number, targetDate: string) => meeting(id, {
      source: 'mcr', reviewSource: 'aptem', occurrenceNumber: null, sequence, targetDate,
    });
    const current = mcm('mcm-7', 7, '2027-02-01');
    const earlier = mcm('mcm-4', 4, '2027-02-06');
    const next = mcm('mcm-8', 8, '2027-01-29');
    const later = mcm('mcm-9', 9, '2027-02-15');
    const plan = aptemMcmBookingPlan([current, earlier, next, later], current.id, null);
    expect(plan.choices.map(({ event }) => event.id)).toEqual([next.id, earlier.id, later.id]);
    expect(plan.recommended).toBe(next);
    const unnumbered = { ...later, sequence: null };
    expect(aptemMcmBookingPlan([current, earlier, next, unnumbered], current.id, null).recommended).toBe(next);
    expect(aptemMcmBookingPlan([current, earlier, unnumbered], current.id, null).recommended).toBe(unnumbered);
  });
});
