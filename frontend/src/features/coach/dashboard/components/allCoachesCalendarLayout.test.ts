import { describe, expect, it } from 'vitest';
import type { CoachCalendarEvent } from '@/pages/coach/shared/calendarEvents';
import { calendarHourRange, calendarTimeSlot, layoutCalendarDay, type CalendarItem } from './allCoachesCalendarLayout';

const coach = { id: 1, name: 'Example Coach', email: 'coach@example.test', caseloadCount: 1, activeLearnerCount: 1 };
const event = (changes: Partial<CoachCalendarEvent> = {}): CoachCalendarEvent => ({
  id: 'example', title: 'Example review', type: 'review', status: 'scheduled', ...changes,
});
const item = (id: string, start: string, duration: number): CalendarItem => ({
  coach, event: event({ id, scheduledTime: start, durationMinutes: duration }),
});

describe('Coach calendar time grid', () => {
  it('positions bookings and curriculum times using their supplied time and duration', () => {
    expect(calendarTimeSlot(event({ scheduledTime: '09:30:00', durationMinutes: 90 }))).toEqual({ start: 570, end: 660 });
    expect(calendarTimeSlot(event({ startHour: 9.5, endHour: 11 }))).toEqual({ start: 570, end: 660 });
    expect(calendarTimeSlot(event({ timeLabel: '09:30 – 11:00' }))).toEqual({ start: 570, end: 660 });
    expect(calendarTimeSlot(event({ timeLabel: '09:30' }))).toEqual({ start: 570, end: 630 });
    expect(calendarTimeSlot(event({ scheduledTime: '00:00', durationMinutes: 30 }))).toEqual({ start: 0, end: 30 });
  });

  it('keeps estimated, missing and not-scheduled times out of the timed grid', () => {
    expect(calendarTimeSlot(event({ isTimeEstimated: true, startHour: 9, endHour: 10 }))).toBeNull();
    expect(calendarTimeSlot(event({ status: 'not-scheduled', scheduledTime: '09:00' }))).toBeNull();
    expect(calendarTimeSlot(event({ status: 'pending', startHour: 9 }))).toBeNull();
    expect(calendarTimeSlot(event({ timeLabel: 'Time TBC' }))).toBeNull();
    expect(calendarTimeSlot(event({ scheduledTime: '26:20' }))).toBeNull();
    expect(calendarTimeSlot(event({ isTimeEstimated: true, scheduledTime: '10:00', durationMinutes: 30 })))
      .toEqual({ start: 600, end: 630 });
  });

  it('separates intersecting bookings but reuses a lane when an earlier booking ends', () => {
    const items = [item('a', '09:00', 60), item('b', '09:30', 60), item('c', '10:00', 60), item('d', '12:00', 60)];
    const before = JSON.stringify(items);
    const { timed, untimed } = layoutCalendarDay(items);
    expect(timed.map(row => [row.event.id, row.lane, row.laneCount])).toEqual([
      ['a', 0, 2], ['b', 1, 2], ['c', 0, 2], ['d', 0, 1],
    ]);
    expect(untimed).toEqual([]);
    expect(JSON.stringify(items)).toBe(before);
  });

  it('retains every simultaneous appointment and prevents short visual cards covering each other', () => {
    const simultaneous = Array.from({ length: 10 }, (_, index) => item(String(index), '09:00', 60));
    const { timed } = layoutCalendarDay(simultaneous);
    expect(timed).toHaveLength(10);
    expect(new Set(timed.map(row => row.lane)).size).toBe(10);
    expect(timed.every(row => row.laneCount === 10)).toBe(true);
    const short = layoutCalendarDay([item('short', '10:00', 5), item('next', '10:05', 5)]).timed;
    expect(short[0].end).toBe(605);
    expect(short[0].displayEnd).toBe(615);
    expect(short[0].lane).not.toBe(short[1].lane);
  });

  it('extends the visible hours for early/late appointments and bounds overnight drawing at midnight', () => {
    const { timed } = layoutCalendarDay([item('early', '06:30', 30), item('late', '23:30', 120)]);
    expect(calendarHourRange(timed)).toEqual({ start: 6, end: 24 });
    expect(timed[1].end).toBe(1530);
    expect(timed[1].displayEnd).toBe(1440);
    expect(calendarTimeSlot(event({ timeLabel: '23:30 - 01:30' }))).toEqual({ start: 1410, end: 1530 });
    expect(calendarHourRange([])).toEqual({ start: 8, end: 18 });
  });

  it('keeps untimed records and their identities available separately', () => {
    const untimed = { coach, event: event({ id: 'unbooked', status: 'not-scheduled', startHour: 9 }) };
    const result = layoutCalendarDay([untimed, item('timed', '12:00', 30)]);
    expect(result.untimed).toEqual([untimed]);
    expect(result.timed.map(row => row.event.id)).toEqual(['timed']);
  });
});
