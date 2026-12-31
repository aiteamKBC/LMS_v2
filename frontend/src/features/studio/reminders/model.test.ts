import { describe, expect, it } from 'vitest';
import { studioReminders, needsReminderAction, reminderVersion } from './model';
import { now, identity, calendar, lectures, monthly, week, meeting, lecture } from './fixtures';

const input = () => ({ identity, now, calendar: calendar(), lectures: lectures(), monthly: monthly(), week: week() });
describe('canonical Studio reminder projection', () => {
  it('projects supported categories without changing source data', () => {
    const data = input(); const before = JSON.stringify(data); const rows = studioReminders(data);
    expect(rows).toHaveLength(6); expect(JSON.stringify(data)).toBe(before);
    expect(rows.filter(needsReminderAction)).toHaveLength(3);
    expect(new Set(rows.map(row => row.category))).toEqual(new Set(['coaching', 'sessions', 'otjh', 'deadlines']));
  });
  it('deduplicates canonical occurrences but preserves same-title meetings with different identities', () => {
    const data = input(); data.calendar.events.push(meeting(), meeting({ id: 'M3', eventKey: 'mcr:3' })); data.lectures.lectures.push(lecture()); data.week.deadlines.push(data.week.deadlines[0]);
    const rows = studioReminders(data); expect(rows).toHaveLength(7);
    expect(rows.filter(row => row.title === 'December coaching')).toHaveLength(2);
  });
  it('never treats an expired date or pending report as evidence of missed attendance', () => {
    const data = input(); data.calendar.events = [meeting({ date: '2026-11-01', scheduledDate: '2026-11-01', reviewAttendance: 'pending' })];
    expect(studioReminders(data).find(row => row.category === 'coaching')?.status).toBe('information');
  });
  it('keeps distinct occurrences of the same learning session', () => {
    const data = input(); data.lectures.lectures = [lecture({ id: 'session-2026-12-08', sessionId: 'session' }), lecture({ id: 'session-2026-12-15', sessionId: 'session', date: '2026-12-15' })];
    expect(studioReminders(data).filter(row => row.category === 'sessions')).toHaveLength(2);
  });
  it('preserves rebooking identity for the shared Studio booking modal and Calendar fallback', () => {
    const row = studioReminders(input()).find(row => row.id === 'coaching:mcr:2');
    expect(row?.status).toBe('missed'); expect(row?.href).toContain('/studio/calendar?event=mcr%3A2'); expect(row?.meetingKey).toBe('mcr:2'); expect(row?.actionLabel).toBe('Reschedule'); expect(row?.joinUrl).toBeNull();
  });
  it('uses the existing seven-day planned-coaching action classification', () => {
    const data = input(); data.calendar.events = [meeting({ status: 'not-scheduled', scheduledDate: null, scheduledTime: null, targetDate: '2026-12-15' }), meeting({ id: 'far', eventKey: 'far', status: 'not-scheduled', scheduledDate: null, targetDate: '2026-12-16' })];
    const rows = studioReminders(data).filter(row => row.category === 'coaching'); expect(rows.map(row => row.status)).toEqual(['action-required', 'upcoming']);
  });
  it('does not offer rescheduling for missed in-progress meetings', () => {
    const data = input(); data.calendar.events = [meeting({ status: 'in-progress', reviewAttendance: 'missed' })];
    const row = studioReminders(data).find(row => row.category === 'coaching'); expect(row?.href).not.toContain('action=');
  });
  it('uses the canonical lecture join window and URL validation', () => {
    const data = input(); const join = (at: string) => studioReminders({ ...data, now: Date.parse(at) }).find(row => row.id === 'session:L1')?.joinUrl;
    expect(join('2026-12-08T09:44:59Z')).toBeNull(); expect(join('2026-12-08T09:45:00Z')).toBe('https://example.test/live'); expect(join('2026-12-08T11:00:00Z')).toBeNull();
    data.lectures.lectures[0].joinUrl = 'javascript:alert(1)'; expect(studioReminders(data).find(row => row.id === 'session:L1')?.joinUrl).toBeNull();
  });
  it('preserves resolved catch-up and cancelled states without continuing a missed reminder', () => {
    const data = input(); data.lectures.lectures = [lecture({ status: 'absent', catchupStatus: 'completed' }), lecture({ id: 'cancelled', sessionId: 'cancelled', status: 'cancelled' })]; data.calendar.events = [meeting({ status: 'cancelled' })];
    const rows = studioReminders(data); expect(rows.find(row => row.category === 'sessions')?.status).toBe('completed'); expect(rows.some(row => row.id.includes('cancelled') || row.category === 'coaching')).toBe(false);
  });
  it('uses server OTJH direction rather than calculating thresholds from display strings', () => {
    const data = input(); data.monthly.summary.differenceDirection = 'up';
    expect(studioReminders(data).find(row => row.category === 'otjh')?.status).toBe('information');
    data.monthly.summary.differenceDirection = 'down'; expect(studioReminders(data).find(row => row.category === 'otjh')?.detail).toContain('Difference: -4 hrs');
  });
  it('keeps date-only deadlines through the whole UK day, including daylight saving', () => {
    const data = input(); data.week.deadlines[0].date = '2026-06-01';
    expect(studioReminders({ ...data, now: Date.parse('2026-06-01T22:59:59Z') }).find(row => row.category === 'deadlines')?.status).toBe('upcoming');
    expect(studioReminders({ ...data, now: Date.parse('2026-06-01T23:00:00Z') }).find(row => row.category === 'deadlines')?.status).toBe('overdue');
  });
  it('does not synthesize monthly submission deadlines, EPA milestones or invalid activity dates', () => {
    const data = input(); data.week.deadlines[0].date = ''; const rows = studioReminders(data);
    expect(rows.some(row => row.category === 'deadlines')).toBe(false); expect(rows.some(row => /EPA|Gateway|monthly submission/i.test(row.title))).toBe(false);
  });
  it('sorts by dates without inventing cross-category priorities, undated summaries last', () => {
    const rows = studioReminders(input()); expect(rows[0].date).toBe('2026-11-08'); expect(rows.at(-1)?.category).toBe('otjh');
  });
  it('versions changed reminders for existing device-scoped read behavior', () => {
    const row = studioReminders(input())[0]; expect(reminderVersion({ ...row, date: '2026-12-31' })).not.toBe(reminderVersion(row));
    expect(reminderVersion({ ...row, time: '14:00' })).not.toBe(reminderVersion(row));
    expect(reminderVersion({ ...row, status: 'completed' })).not.toBe(reminderVersion(row));
  });
});
