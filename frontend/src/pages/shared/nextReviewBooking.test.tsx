import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { ReviewFieldDefinition, ReviewSectionDefinition } from '@/api/reviewInstances';
import { answersAfterConfirmedMcmBooking, confirmedNextMcmBooking, isNextMcmDateQuestion, isNextMeetingQuestion, NEXT_MCM_DELAY_REASON, NEXT_MEETING_QUESTION, nextReviewBooking, nextReviewBookingUrl, withNextMcmDelayReasonLabel, type NextBookingEvent } from './nextReviewBooking';
import { NextReviewBookingLink } from './NextReviewBookingLink';
import { NextMcmBookingDetails } from './NextMcmBookingDetails';

const meeting = (id: string, overrides: Partial<NextBookingEvent> = {}): NextBookingEvent => ({
  id, eventKey: id, source: 'progress-review', learnerId: '12', reviewTemplateId: 'PR-TEMPLATE',
  occurrenceNumber: Number(id.slice(-1)), targetDate: `2026-1${id.slice(-1)}-10`,
  status: 'not-scheduled', ...overrides,
});

describe('next review booking action', () => {
  it('explains the MCM No reason and switches to Yes only after a confirmed booking', () => {
    const reason = { id: 'reason', title: 'Why?', fieldType: 'text_multiline', required: true } as ReviewFieldDefinition;
    const confirmation = { id: 'confirmation', title: NEXT_MEETING_QUESTION,
      fieldType: 'boolean_case_block', noFields: [reason] } as ReviewFieldDefinition;
    const date = { id: 'date', title: 'The date for the next coaching session is', fieldType: 'date' } as ReviewFieldDefinition;
    const sections = [{ id: 'close', enabled: true, fields: [confirmation] }] as ReviewSectionDefinition[];

    expect(withNextMcmDelayReasonLabel(sections, 'mcm')[0].fields[0].noFields?.[0].title).toBe(NEXT_MCM_DELAY_REASON);
    expect(withNextMcmDelayReasonLabel(sections, 'aptem_mcm')[0].fields[0].noFields?.[0].title).toBe(NEXT_MCM_DELAY_REASON);
    expect(withNextMcmDelayReasonLabel(sections, 'progress_review')).toBe(sections);
    expect(reason.title).toBe('Why?');

    const pending = { confirmation: 'no', reason: 'Booking will be arranged later', other: 'keep' };
    expect(answersAfterConfirmedMcmBooking(pending, confirmation, date, '2026-12-20')).toBe(pending);
    expect(answersAfterConfirmedMcmBooking(pending, confirmation, date, '2026-12-20', true)).toEqual({
      confirmation: 'yes', date: '2026-12-20', other: 'keep',
    });
    expect(pending.reason).toBe('Booking will be arranged later');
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
});
