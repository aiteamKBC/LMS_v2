import { beforeEach, expect, it, vi } from 'vitest';
import { fetchCoachReviewSlots } from './reviewInstances';

const coachFetch = vi.hoisted(() => vi.fn());
const coachViewAs = vi.hoisted(() => vi.fn());
vi.mock('@/lib/coachFetch', () => ({ coachFetch }));
vi.mock('@/lib/coachViewAs', () => ({ coachViewAs }));

const json = (value: unknown) => new Response(JSON.stringify(value), {
  headers: { 'content-type': 'application/json' },
});

beforeEach(() => {
  coachFetch.mockReset();
  coachViewAs.mockReset();
  coachViewAs.mockReturnValue(null);
});

it('reconciles a coach date before reading available times', async () => {
  coachFetch.mockResolvedValueOnce(json({ needsReview: 1, releasedEventKeys: ['review:synthetic'] }));
  coachFetch.mockResolvedValueOnce(json({ times: ['11:00'] }));
  const onCalendarConflict = vi.fn();
  const onBookingReleased = vi.fn();

  const times = await fetchCoachReviewSlots(7, '2027-01-15', 60, {
    onCalendarConflict, onBookingReleased,
  });

  expect(times).toEqual(['11:00']);
  expect(coachFetch.mock.calls[0][0]).toBe('/coach_api/coach/reviews/outlook-reconcile');
  expect(coachFetch.mock.calls[0][1].method).toBe('POST');
  expect(JSON.parse(coachFetch.mock.calls[0][1].body)).toEqual({ date: '2027-01-15' });
  expect(coachFetch.mock.calls[1][0]).toContain('/coach_api/coach/reviews/availability?');
  expect(onCalendarConflict).toHaveBeenCalledWith(1);
  expect(onBookingReleased).toHaveBeenCalledWith(['review:synthetic']);
});

it('keeps administrator view-as availability read-only', async () => {
  coachViewAs.mockReturnValue({ email: 'coach@example.test' });
  coachFetch.mockResolvedValueOnce(json({ times: ['11:00'] }));

  expect(await fetchCoachReviewSlots(7, '2027-01-15', 60)).toEqual(['11:00']);
  expect(coachFetch).toHaveBeenCalledTimes(1);
  expect(coachFetch.mock.calls[0][0]).toContain('/coach_api/coach/reviews/availability?');
});

it('refuses to show slots when Outlook could not be checked, without a server error', async () => {
  // The endpoint reports an unfinished check in the body so a healthy release
  // is not recorded as serving 5xx; booking must still stop here.
  coachFetch.mockResolvedValueOnce(json({
    released: 0, releasedEventKeys: [], needsReview: 0,
    unverified: true, error: 'AVAILABILITY_UNAVAILABLE',
    message: 'Outlook could not confirm Review bookings. Retry.',
  }));
  const onCalendarConflict = vi.fn();

  await expect(fetchCoachReviewSlots(7, '2027-01-15', 60, { onCalendarConflict }))
    .rejects.toThrow('Outlook could not confirm Review bookings. Retry.');

  expect(coachFetch).toHaveBeenCalledTimes(1);
  expect(onCalendarConflict).not.toHaveBeenCalled();
});
