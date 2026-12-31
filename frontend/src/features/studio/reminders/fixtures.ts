// Synthetic fixtures shared by the focused reminder tests; never loaded by application code.
import type { LearnerCalendarEvent, LearnerCalendarResponse } from '@/api/learnerCalendar';
import type { AttendanceLecture, AttendanceWorkspace } from '@/api/attendanceLectures';
import type { DashboardMonthlyPlan } from '@/api/dashboardMonthly';
import type { OverviewWeek } from '@/api/learnerOverview';

export const now = Date.parse('2026-12-08T10:00:00Z');
export const identity = { kind: 'commercial' as const, id: '125' };
export function meeting(changes: Partial<LearnerCalendarEvent> = {}): LearnerCalendarEvent {
  return { id: 'MCM1', eventKey: 'mcr:1', title: 'December coaching', source: 'mcr', type: 'coaching', sequence: 1, status: 'scheduled', date: '2026-12-08', targetDate: '2026-12-08', scheduledDate: '2026-12-08', scheduledTime: '11:00', durationMinutes: 60, coachName: 'Coach', coachEmail: '', meetingProvider: 'teams', meetingLink: 'https://example.test/meeting', notes: '', ...changes };
}
export function lecture(changes: Partial<AttendanceLecture> = {}): AttendanceLecture {
  return { id: 'L1', sessionId: 'session-1', reportId: '', date: '2026-12-08', title: 'Campaign workshop', moduleId: 'M1', module: 'Marketing', source: 'kbc-attendance', startTime: '10:00', endTime: '11:00', durationMinutes: 60, startsAt: '2026-12-08T10:00:00Z', endsAt: '2026-12-08T11:00:00Z', joinUrl: 'https://example.test/live', contentSummary: '', ksbs: [], activities: [], status: 'upcoming', catchupStatus: null, updatedAt: null, canReportAbsence: false, absenceReport: null, ...changes };
}
export function calendar(): LearnerCalendarResponse { return { learner: { kind: 'commercial', id: 125 }, currentCoach: { name: 'Coach', email: 'coach@example.test' }, events: [meeting(), meeting({ id: 'MCM2', eventKey: 'mcr:2', title: 'November coaching', scheduledDate: '2026-11-08', date: '2026-11-08', targetDate: '2026-11-08', reviewAttendance: 'missed' })] }; }
export function lectures(): AttendanceWorkspace { return { lectures: [lecture(), lecture({ id: 'L2', sessionId: 'session-2', title: 'Missed learning workshop', date: '2026-11-08', status: 'absent', startsAt: '2026-11-08T10:00:00Z', endsAt: '2026-11-08T11:00:00Z' })], totals: { total: 2, attended: 0, absent: 1, covered: 0, upcoming: 1, attendanceRate: 0 }, summary: null, modules: [], mode: { available: true, mode: 'live', requestedMode: null, status: 'active', emailSent: false, managerAvailable: false, remindersEnabled: false, updatedAt: null }, recentActivity: [] }; }
export function monthly(): DashboardMonthlyPlan { return { version: 2, month: '2026-12', title: 'December 2026', refreshAt: '2099-01-01T00:00:00Z', navigation: { previous: '2026-11', next: null }, summary: { requiredHours: '10 hrs', achievedHours: '6 hrs', difference: '-4 hrs', differenceDirection: 'down', differenceTone: null, ksbs: [] }, activitiesHref: null, reviews: [], assignments: [], lectures: [] }; }
export function week(): OverviewWeek { return { weekStart: '2026-12-07', weekEnd: '2026-12-13', timezone: 'Europe/London', modules: [], deadlines: [{ id: 'native:A1', title: 'Campaign assignment', type: 'assignment', date: '2026-12-10', subjectId: 'current:M1' }], undatedActivities: 0, expectedHours: null, missingExpectedHours: 0, otjh: { actual: null, historical: null, new: 0, undatedHistoricalRows: 0 } }; }
