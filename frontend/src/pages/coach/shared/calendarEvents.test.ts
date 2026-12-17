import { beforeEach, describe, expect, it, vi } from 'vitest';

const coachFetch = vi.fn();

vi.mock('@/lib/coachFetch', () => ({ coachFetch }));

const booking = {
  learnerId: '101',
  sessionType: 'catch-up',
  scheduledDate: '2099-01-01',
  scheduledTime: '10:00',
  durationMinutes: 60,
  timezoneOffsetMinutes: 0,
  notes: 'Support',
};

it('requests progress review sign-off only for a timetable that needs it', async () => {
  const { fetchCoachCalendarEvents } = await import('./calendarEvents');
  const fetch = vi.fn(() => Promise.resolve(new Response('{"events":[]}')));
  vi.stubGlobal('fetch', fetch);
  try {
    await fetchCoachCalendarEvents(undefined);
    await fetchCoachCalendarEvents(undefined, { includeProgressReviewSignoff: true });
    expect(fetch).toHaveBeenNthCalledWith(1, '/coach_api/coach/timetable', expect.anything());
    expect(fetch).toHaveBeenNthCalledWith(2, '/coach_api/coach/timetable?include_progress_review_signoff=1', expect.anything());
  } finally {
    vi.unstubAllGlobals();
  }
});

describe('Coach calendar booking idempotency', () => {
  beforeEach(() => {
    coachFetch.mockReset();
    coachFetch.mockResolvedValue(new Response(JSON.stringify({ event: { eventKey: 'event-1' } }), {
      status: 201,
      headers: { 'Content-Type': 'application/json' },
    }));
  });

  it('derives the same key for the same logical booking', async () => {
    const { calendarBookingIdempotencyKey } = await import('./calendarEvents');
    await expect(calendarBookingIdempotencyKey(booking)).resolves.toBe(
      await calendarBookingIdempotencyKey({ ...booking }),
    );
  });

  it('sends the original slot when rescheduling an in-progress review', async () => {
    const { scheduleCoachCalendarEvent } = await import('./calendarEvents');
    await scheduleCoachCalendarEvent({ id: 'review-1', eventKey: 'review-1', title: 'MCM', type: 'review',
      status: 'in-progress', scheduledDate: '2099-01-02', scheduledTime: '10:00', durationMinutes: 60 },
    { date: '2099-01-03', time: '11:00', durationMinutes: 45 });
    expect(JSON.parse(coachFetch.mock.calls[0][1].body)).toMatchObject({
      expectedBooking: { scheduledDate: '2099-01-02', scheduledTime: '10:00', durationMinutes: 60 },
      scheduledDate: '2099-01-03', scheduledTime: '11:00', durationMinutes: 45,
    });
  });

  it('centralizes the Idempotency-Key header on booking requests', async () => {
    const { bookCoachCalendarEvent } = await import('./calendarEvents');

    await bookCoachCalendarEvent(booking);
    await bookCoachCalendarEvent({ ...booking });

    const firstHeaders = new Headers(coachFetch.mock.calls[0][1].headers);
    const secondHeaders = new Headers(coachFetch.mock.calls[1][1].headers);
    expect(firstHeaders.get('Idempotency-Key')).toMatch(/^coach-book:/);
    expect(secondHeaders.get('Idempotency-Key')).toBe(firstHeaders.get('Idempotency-Key'));
  });

  it('uses a different key when a logical booking field changes', async () => {
    const { calendarBookingIdempotencyKey } = await import('./calendarEvents');

    const first = await calendarBookingIdempotencyKey(booking);
    const second = await calendarBookingIdempotencyKey({ ...booking, scheduledTime: '11:00' });

    expect(second).not.toBe(first);
  });

  it('uses a new key for a separate booking intent with the same details', async () => {
    const { bookCoachCalendarEvent } = await import('./calendarEvents');
    await bookCoachCalendarEvent(booking, 'intent-one');
    await bookCoachCalendarEvent(booking, 'intent-one');
    await bookCoachCalendarEvent(booking, 'intent-two');

    const keys = coachFetch.mock.calls.map(call => new Headers(call[1].headers).get('Idempotency-Key'));
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[0]);
  });
});

describe('Coach calendar time labels', () => {
  it('renders a booked meeting as a start and end time', async () => {
    const { formatTimeRangeLabel } = await import('./calendarEvents');
    expect(formatTimeRangeLabel({ scheduledTime: '23:30', durationMinutes: 60 } as never)).toBe('23:30 - 00:30');
  });
});

describe('Coach working week', () => {
  it('returns the current Monday through Friday with full-day boundaries', async () => {
    const { getCurrentWorkWeekRange } = await import('./calendarEvents');
    const { start, end } = getCurrentWorkWeekRange(new Date('2026-09-23T12:00:00'));
    expect(start.getDay()).toBe(1);
    expect(end.getDay()).toBe(5);
    expect(start).toEqual(new Date(2026, 8, 21, 0, 0, 0, 0));
    expect(end).toEqual(new Date(2026, 8, 25, 23, 59, 59, 999));
  });

  it('returns only the following Monday through Friday', async () => {
    const { getNextWorkWeekRange } = await import('./calendarEvents');
    const { start, end } = getNextWorkWeekRange(new Date('2026-09-23T12:00:00'));
    expect(start).toEqual(new Date(2026, 8, 28, 0, 0, 0, 0));
    expect(end).toEqual(new Date(2026, 9, 2, 23, 59, 59, 999));
  });
});

describe('Coach calendar status and month boundaries', () => {
  it('recognizes a confirmed imported event with a booked date and time as reschedulable', async () => {
    const { hasScheduledSlot } = await import('./calendarEvents');
    expect(hasScheduledSlot({ status: 'confirmed', scheduledDate: '2026-09-23', scheduledTime: '11:00' } as never)).toBe(true);
    expect(hasScheduledSlot({ status: 'confirmed', scheduledDate: '2026-09-23' } as never)).toBe(false);
  });

  it('treats only completed as completed while retaining legacy confirmed as a distinct status', async () => {
    const { isCompletedEvent } = await import('./calendarEvents');
    expect(isCompletedEvent({ status: 'completed' } as never)).toBe(true);
    expect(isCompletedEvent({ status: 'confirmed' } as never)).toBe(false);
  });

  it.each([
    ['start of month', '2026-09-01', true],
    ['end of month', '2026-09-30', true],
    ['start of next month', '2026-10-01', false],
  ])('handles %s without crossing the selected month', async (_label, date, expected) => {
    const { isEventInMonth } = await import('./calendarEvents');
    expect(isEventInMonth({ date } as never, new Date('2026-09-15T12:00:00'))).toBe(expected);
  });

  it('keeps due and overdue boundaries on the calendar date', async () => {
    const { isAtRiskEvent, isDueSoonEvent } = await import('./calendarEvents');
    const dueToday = { status: 'not-scheduled', targetDate: '2026-09-14' } as never;
    expect(isAtRiskEvent(dueToday, new Date('2026-09-14T23:59:59'))).toBe(false);
    expect(isAtRiskEvent(dueToday, new Date('2026-09-15T00:00:00'))).toBe(true);
    expect(isDueSoonEvent({ status: 'not-scheduled', targetDate: '2026-09-28' } as never, new Date('2026-09-14T00:00:00'))).toBe(true);
    expect(isDueSoonEvent({ status: 'not-scheduled', targetDate: '2026-09-29' } as never, new Date('2026-09-14T00:00:00'))).toBe(false);
  });

  it('allows Join only for a link-backed meeting on or before today', async () => {
    const { canJoinMeeting } = await import('./calendarEvents');
    const now = new Date('2026-09-14T10:00:00');
    expect(canJoinMeeting({ status: 'scheduled', scheduledDate: '2026-09-20', meetingLink: 'https://teams.test/future' } as never, now)).toBe(false);
    expect(canJoinMeeting({ status: 'scheduled', scheduledDate: '2026-09-14', meetingLink: 'https://teams.test/today' } as never, now)).toBe(true);
    expect(canJoinMeeting({ status: 'completed', scheduledDate: '2026-09-14', meetingLink: 'https://teams.test/completed' } as never, now)).toBe(false);
  });
});

describe('Coach calendar API errors', () => {
  beforeEach(() => {
    coachFetch.mockReset();
  });

  it('surfaces the readable reason instead of the machine code on a booking conflict', async () => {
    coachFetch.mockResolvedValue(new Response(JSON.stringify({
      error: 'learner_schedule_conflict',
      message: 'You already have “Support 2” booked for Monday, 2 August 2027 at 10:00.',
      request_id: 'req-1',
    }), { status: 409, headers: { 'Content-Type': 'application/json' } }));

    const { bookCoachCalendarEvent } = await import('./calendarEvents');

    await expect(bookCoachCalendarEvent(booking)).rejects.toMatchObject({
      message: 'You already have “Support 2” booked for Monday, 2 August 2027 at 10:00.',
      status: 409,
    });
  });

  it('still prefers detail, and keeps the code when no readable text is sent', async () => {
    const { bookCoachCalendarEvent } = await import('./calendarEvents');

    coachFetch.mockResolvedValue(new Response(JSON.stringify({ detail: 'This learner is busy at that time.' }),
      { status: 409, headers: { 'Content-Type': 'application/json' } }));
    await expect(bookCoachCalendarEvent(booking)).rejects.toThrow('This learner is busy at that time.');

    coachFetch.mockResolvedValue(new Response(JSON.stringify({ error: 'calendar_sync_failed' }),
      { status: 500, headers: { 'Content-Type': 'application/json' } }));
    await expect(bookCoachCalendarEvent(booking)).rejects.toThrow('calendar_sync_failed');
  });
});
