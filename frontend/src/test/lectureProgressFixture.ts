import type { AttendanceLecture, AttendanceWorkspace } from '@/api/attendanceLectures';

export function lectureFixture(id: string, status: AttendanceLecture['status'], extra: Partial<AttendanceLecture> = {}): AttendanceLecture {
  return { id, sessionId: id, reportId: id, date: '2026-12-01', title: `Lecture ${id}`,
    moduleId: 'native:M1', module: 'Module', source: 'microsoft-teams', startTime: '10:00', endTime: '12:00',
    durationMinutes: 120, contentSummary: '', ksbs: [], activities: [], status,
    liveAttendanceStatus: status === 'completed' || status === 'late' ? 'present' : status,
    counted: ['completed', 'late', 'absent'].includes(status), catchupStatus: null,
    updatedAt: null, canReportAbsence: false, absenceReport: null, ...extra };
}

export function lectureProgressFixture(): AttendanceWorkspace {
  return { lectures: Array.from({ length: 16 }, (_, i) => lectureFixture(String(i), i < 11 ? 'completed' : i < 13 ? 'absent' : 'upcoming')),
    modules: [{ id: 'native:M1', title: 'Module' }], summary: null,
    totals: { total: 16, attended: 11, absent: 2, covered: 0, upcoming: 3, attendanceRate: 85 },
    mode: { available: true, mode: 'live', requestedMode: null, status: '', emailSent: false,
      managerAvailable: false, remindersEnabled: false, updatedAt: null }, recentActivity: [] };
}
