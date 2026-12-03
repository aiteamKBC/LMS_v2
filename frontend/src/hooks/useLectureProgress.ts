import type { LearnerKind } from '@/api/learnerDetail';
import { fetchAttendanceWorkspace, peekAttendanceWorkspace } from '@/api/attendanceLectures';
import { useLiveLearnerRead } from './useLiveLearnerRead';
import { useRefreshOnReturn } from './useRefreshOnReturn';
import { programmeLectureProgress } from '@/pages/learner/attendance/lectureProgress';

export function useLectureProgress(kind: LearnerKind | undefined, id: string | undefined, enabled: boolean, active = true) {
  const read = useLiveLearnerRead(kind, id, enabled, fetchAttendanceWorkspace, peekAttendanceWorkspace, active);
  useRefreshOnReturn(read.refresh, { enabled: enabled && active && !!kind && !!id });
  return { ...read, progress: read.data && !read.error ? programmeLectureProgress(read.data) : null };
}
