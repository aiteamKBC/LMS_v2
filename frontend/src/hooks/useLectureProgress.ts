import type { LearnerKind } from '@/api/learnerDetail';
import { fetchLectureProgress, peekLectureProgress } from '@/api/lectureProgress';
import { useLiveLearnerRead } from './useLiveLearnerRead';
import { useRefreshOnReturn } from './useRefreshOnReturn';

export function useLectureProgress(kind: LearnerKind | undefined, id: string | undefined, enabled: boolean, active = true) {
  const read = useLiveLearnerRead(kind, id, enabled, fetchLectureProgress, peekLectureProgress, active);
  useRefreshOnReturn(read.refresh, { enabled: enabled && active && !!kind && !!id });
  return { ...read, progress: read.data && !read.error ? read.data.programme : null };
}
