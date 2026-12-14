import type { DirectoryCoach } from '@/api/coachDirectory';
import { needsScheduling, type CoachCalendarEvent } from '@/pages/coach/shared/calendarEvents';

export interface CalendarItem {
  coach: DirectoryCoach;
  event: CoachCalendarEvent;
}

export interface PositionedCalendarItem extends CalendarItem {
  start: number;
  end: number;
  displayEnd: number;
  lane: number;
  laneCount: number;
}

function clockMinutes(value?: string | null) {
  const match = /^(\d{1,2}):([0-5]\d)(?::[0-5]\d)?$/.exec(value?.trim() || '');
  if (!match || Number(match[1]) > 23) return null;
  return Number(match[1]) * 60 + Number(match[2]);
}

/** Use the supplied wall-clock time, without converting it to the device timezone. */
export function calendarTimeSlot(event: CoachCalendarEvent): { start: number; end: number } | null {
  if (needsScheduling(event)) return null;
  const bookedStart = clockMinutes(event.scheduledTime);
  if (bookedStart === null && event.isTimeEstimated) return null;
  const range = /^(\d{1,2}:[0-5]\d)\s*[-–]\s*(\d{1,2}:[0-5]\d)$/.exec(event.timeLabel?.trim() || '');
  const labelledStart = clockMinutes(range ? range[1] : event.timeLabel);
  const numericStart = typeof event.startHour === 'number' && Number.isFinite(event.startHour)
    && event.startHour >= 0 && event.startHour < 24 ? Math.min(1439, Math.round(event.startHour * 60)) : null;
  const start = bookedStart ?? labelledStart ?? numericStart;
  if (start === null) return null;
  const labelledEnd = range ? range[2] === '24:00' ? 1440 : clockMinutes(range[2]) : null;
  const numericEnd = typeof event.endHour === 'number' && Number.isFinite(event.endHour)
    ? Math.round(event.endHour * 60) : null;
  const suppliedEnd = labelledEnd !== null && labelledEnd < start ? labelledEnd + 1440 : labelledEnd ?? numericEnd;
  // Match the existing calendar's 60-minute default when duration is absent.
  const duration = typeof event.durationMinutes === 'number' && Number.isFinite(event.durationMinutes) && event.durationMinutes > 0
    ? event.durationMinutes
    : suppliedEnd !== null && suppliedEnd > start ? suppliedEnd - start : 60;
  return { start, end: start + duration };
}

export function layoutCalendarDay(items: CalendarItem[]) {
  const timed: PositionedCalendarItem[] = [];
  const untimed: CalendarItem[] = [];
  items.forEach(item => {
    const slot = calendarTimeSlot(item.event);
    if (!slot) { untimed.push(item); return; }
    timed.push({ ...item, ...slot, displayEnd: Math.min(1440, Math.max(slot.end, slot.start + 15)), lane: 0, laneCount: 1 });
  });
  timed.sort((left, right) => left.start - right.start || right.end - left.end);
  let cluster: PositionedCalendarItem[] = [];
  let laneEnds: number[] = [];
  let clusterEnd = -1;
  const finishCluster = () => cluster.forEach(item => { item.laneCount = laneEnds.length; });
  timed.forEach(item => {
    if (item.start >= clusterEnd) {
      finishCluster();
      cluster = [];
      laneEnds = [];
    }
    const available = laneEnds.findIndex(end => end <= item.start);
    item.lane = available < 0 ? laneEnds.length : available;
    laneEnds[item.lane] = item.displayEnd;
    cluster.push(item);
    clusterEnd = Math.max(...laneEnds);
  });
  finishCluster();
  return { timed, untimed };
}

export function calendarHourRange(items: PositionedCalendarItem[]) {
  return {
    start: Math.min(8, ...items.map(item => Math.floor(item.start / 60))),
    end: Math.max(18, ...items.map(item => Math.ceil(item.displayEnd / 60))),
  };
}
