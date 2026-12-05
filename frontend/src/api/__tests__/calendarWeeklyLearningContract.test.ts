import { describe, expect, it } from 'vitest';
import { validateWeeklyLearning, type WeeklyLearningResponse } from '../weeklyLearningContract';

const resource: WeeklyLearningResponse = {
  modules: [{ id: 'M1', title: 'Synthetic module' }],
  weeks: [{ id: 'M1:1', moduleId: 'M1', weekId: 'W1', weekNumber: 1, slotNumber: 1,
    weekBoundaryMode: 'calendar', sessionCount: 2, kind: 'live-session', title: 'Week 1',
    startDate: '2026-11-23', endDate: '2026-11-29', status: 'upcoming', progress: 0,
    completedActivities: 0, totalActivities: 1, attendance: 'unmarked', sessionState: 'unscheduled', holidayNote: '', holidays: [] }],
  selectedWeek: { weekId: 'M1:1', summary: { ksbCount: 0, achievedKsbCount: 0, otjhHours: 0, plannedOtjhHours: 1, untimedActivities: 0 },
    liveSession: null, activities: [{ id: 'R1', title: 'Reading', type: 'reading', status: 'not-started', isQuiz: false,
      expectedHours: 1, actualHours: 0, durationMinutes: null, quizDuration: null, quizTimeUnit: null,
      ksbCodes: [], contentAvailable: true }] },
};
const week = resource.selectedWeek!;

describe('calendar-week session contract', () => {
  const session = { id: 'O1', title: 'Lecture', date: '2026-11-23', startTime: '10:00', endTime: '12:00',
    start: '2026-11-23T10:00:00Z', durationMinutes: 120, status: 'scheduled',
    sessionState: 'upcoming' as const, attendance: 'upcoming' as const, joinUrl: 'https://example.test/one' };
  const second = { ...session, id: 'O2', date: '2026-11-25', start: '2026-11-25T10:00:00Z', joinUrl: 'https://example.test/two' };
  it('retains both session identities and links without changing the primary field', () => {
    const response = { ...resource, selectedWeek: { ...week, liveSession: session, liveSessions: [session, second] } };
    expect(validateWeeklyLearning(response)).toBe(response);
    expect(response.selectedWeek.liveSessions.map(item => item.joinUrl))
      .toEqual(['https://example.test/one', 'https://example.test/two']);
  });
  it('rejects duplicate, malformed, and mismatched session lists', () => {
    for (const sessions of [[session, session], [null], [{ ...session, start: 'invalid' }], [second]]) {
      const response = { ...resource, selectedWeek: { ...week, liveSession: session, liveSessions: sessions } };
      expect(() => validateWeeklyLearning(response as unknown as WeeklyLearningResponse)).toThrow('incomplete');
    }
  });
  it('accepts a reading week without meetings and retains its activities', () => {
    const response = { ...resource, weeks: [{ ...resource.weeks[0], kind: 'reading-week' as const, sessionCount: 0 }],
      selectedWeek: { ...week, liveSession: null, liveSessions: [] } };
    expect(validateWeeklyLearning(response).selectedWeek?.activities).toEqual(week.activities);
  });
});
