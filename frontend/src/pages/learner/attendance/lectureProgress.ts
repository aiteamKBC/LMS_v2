import type { AttendanceLecture, AttendanceWorkspace } from '@/api/attendanceLectures';
import { isAbsentLecture, isAttendedLecture } from './lectureCounts';
import { attendanceLecturesForDisplay, attendanceModuleGroups } from './moduleGroups';

export type LectureProgress = {
  attended: number; total: number; absent: number; upcoming: number;
  inProgress: number; unmarked: number; percent: number | null;
};

/** The Attendance register owns outcomes; progress uses its entire scheduled plan. */
export function lectureProgress(rows: readonly AttendanceLecture[]): LectureProgress {
  const lectures = [...new Map(rows.filter(row => row.status !== 'cancelled' && row.countsTowardLectureProgress !== false)
    .map(row => [row.id, row])).values()];
  let attended = 0, absent = 0, upcoming = 0, inProgress = 0, unmarked = 0;
  for (const row of lectures) {
    if (isAttendedLecture(row)) attended++;
    else if (isAbsentLecture(row)) absent++;
    else if ((row.liveAttendanceStatus || row.status) === 'upcoming') upcoming++;
    else if ((row.liveAttendanceStatus || row.status) === 'in_progress') inProgress++;
    else unmarked++;
  }
  return { attended, total: lectures.length, absent, upcoming, inProgress, unmarked,
    percent: lectures.length ? Math.round(attended / lectures.length * 1000) / 10 : null };
}

export function programmeLectureProgress(workspace: AttendanceWorkspace): LectureProgress {
  return lectureProgress(attendanceLecturesForDisplay(workspace.lectures, workspace.modules));
}

export function lectureProgressModuleIdentity(module: { id: string; title: string; moduleId?: string | null }): string {
  // A previous-learning subject may explicitly link to a current catalogue
  // module. Keep that verified link ahead of legacy title-key compatibility.
  return module.moduleId ? `native:${module.moduleId}`
    : module.id.startsWith('current:') ? `native:${module.id.slice(8)}`
    : module.id.startsWith('legacy:') ? `legacy:${module.title.trim().replace(/\s+/g, ' ').toLowerCase()}` : module.id;
}

export function moduleLectureProgress(workspace: AttendanceWorkspace, module: { id: string; title: string; moduleId?: string | null }): LectureProgress | null {
  const groups = attendanceModuleGroups(workspace.modules);
  const identity = lectureProgressModuleIdentity(module);
  const group = groups.find(item => item.moduleIds.includes(identity));
  // Never combine same-name deliveries or guess a historical-to-current link.
  if (!group) return null;
  return lectureProgress(attendanceLecturesForDisplay(workspace.lectures, workspace.modules)
    .filter(row => group.moduleIds.includes(row.moduleId)));
}

export function lectureProgressBreakdown(progress: LectureProgress): string {
  return [`${progress.absent} absent`, `${progress.upcoming} upcoming`,
    ...(progress.inProgress ? [`${progress.inProgress} in progress`] : []),
    ...(progress.unmarked ? [`${progress.unmarked} awaiting outcome`] : [])].join(' · ');
}
