import { describe, expect, it } from 'vitest';
import { calendar, meeting } from '../reminders/fixtures';
import { combineMeetingSources, studioMeetings, type StudioMeetingKind } from './model';
import type { LearnerCalendarEvent } from '@/api/learnerCalendar';

const now = Date.parse('2026-12-08T11:30:00Z');
function projection(kind: StudioMeetingKind, changes: Partial<LearnerCalendarEvent> = {}) {
  const data = calendar();
  data.currentCoach = undefined;
  data.events = [meeting({ source: kind, coachEmail: 'coach@example.test', ...changes })];
  return studioMeetings(data, now).all[0];
}
describe.each(['mcr', 'progress-review'] as const)('%s canonical Studio actions', kind => {
  it('offers Schedule only on an assigned eligible occurrence', () => {
    expect(projection(kind, { status: 'not-scheduled', scheduledDate: null }).bookingAction).toBe('schedule');
    expect(projection(kind, { status: 'not-scheduled', coachEmail: '' }).bookingAction).toBeNull();
    expect(projection(kind, { status: 'not-scheduled', coachEmail: '' }).unavailableReason).toContain('No coach');
  });
  it('views a future booking and joins the currently available meeting', () => {
    expect(projection(kind, { scheduledDate: '2026-12-09' }).primaryLabel).toBe('View Booking');
    expect(projection(kind).primaryLabel).toBe('Join Meeting');
  });
  it('offers a separate reschedule action for upcoming bookings without changing View or Join', () => {
    const future = projection(kind, { scheduledDate: '2026-12-09' });
    expect(future.canReschedule).toBe(true);
    expect(future.primaryLabel).toBe('View Booking');
    expect(future.bookingAction).toBeNull();
    const today = projection(kind, { scheduledTime: '12:00' });
    expect(today.canReschedule).toBe(true);
    expect(today.primaryLabel).toBe('Join Meeting');
    expect(projection(kind).canReschedule).toBe(false);
    expect(projection(kind, { scheduledDate: '2026-12-07' }).canReschedule).toBe(false);
  });
  it.each([
    { organizerManaged: true }, { changeClosed: true },
    { status: 'completed' }, { status: 'cancelled' }, { status: 'in-progress' },
    { reviewAttendance: 'attended' }, { reviewAttendance: 'pending' },
  ] satisfies Partial<LearnerCalendarEvent>[])('keeps ineligible upcoming bookings read-only (%j)', changes => {
    expect(projection(kind, { scheduledDate: '2026-12-09', ...changes }).canReschedule).toBe(false);
  });
  it('uses the existing booking even when the current coach is unassigned', () => {
    expect(projection(kind, { scheduledDate: '2026-12-09', coachEmail: '' }).canReschedule).toBe(true);
  });
  it('does not infer missed from start or end, and hides an expired join link', () => {
    expect(projection(kind).bookingAction).toBeNull();
    const ended = projection(kind, { scheduledTime: '10:00' });
    expect(ended.bookingAction).toBeNull(); expect(ended.joinUrl).toBeNull();
    expect(projection(kind, { scheduledDate: '2026-12-07' }).bookingAction).toBeNull();
  });
  it('rebooks authoritative missed meetings only after their known end', () => {
    expect(projection(kind, { reviewAttendance: 'missed', scheduledTime: '10:00' }).primaryLabel).toBe('Reschedule');
    expect(projection(kind, { reviewAttendance: 'missed' }).bookingAction).toBeNull();
    expect(projection(kind, { reviewAttendance: 'missed', status: 'in-progress' }).bookingAction).toBeNull();
  });
  it.each(['pending', 'unavailable', 'attended'] as const)('does not rebook %s attendance', reviewAttendance => {
    expect(projection(kind, { reviewAttendance, scheduledDate: '2026-12-07' }).bookingAction).toBeNull();
  });
  it('preserves completion and cancellation even with stale missed attendance', () => {
    expect(projection(kind, { status: 'completed', reviewAttendance: 'missed' }).primaryLabel).toBe('Completed');
    expect(projection(kind, { status: 'cancelled', reviewAttendance: 'missed' }).bookingAction).toBeNull();
  });
  it('honours replacement attendance reset instead of carrying a missed result forward', () => {
    const next = projection(kind, { scheduledDate: '2026-12-09', reviewAttendance: null, meetingOutcome: 'ended' });
    expect(next.primaryLabel).toBe('View Booking'); expect(next.bookingAction).toBeNull();
  });
  it('selects the next canonical cycle without generating an occurrence or dropping history', () => {
    const data = calendar(); data.events = [meeting({ source: kind, status: 'completed' }), meeting({ source: kind, id: 'next', eventKey: 'next', status: 'not-scheduled', scheduledDate: null, targetDate: '2027-01-01', coachEmail: 'coach@example.test' })];
    const result = studioMeetings(data, now);
    expect(result.current[kind]?.key).toBe('next'); expect(result.all).toHaveLength(2);
    expect(studioMeetings({ ...data, events: [] }, now).current[kind]).toBeUndefined();
  });
});
it('deduplicates durable occurrences and uses only the PR service source selection', () => {
  const data = calendar(); const pr = meeting({ source: 'progress-review', id: 'pr', eventKey: 'pr' });
  data.events.push(pr, data.events[0]);
  const reviews = { ...data, events: [{ ...pr, status: 'completed' }] };
  const combined = combineMeetingSources(data, reviews);
  const result = studioMeetings(combined, now);
  expect(result.all).toHaveLength(3);
  expect(result.current['progress-review']?.statusLabel).toBe('Completed');
  expect(combineMeetingSources(data, null)?.events.some(e => e.source === 'progress-review')).toBe(false);
});
