import type { LearnerKind } from './learnerDetail';
import { peekLearnerJson, readLearnerJson } from './learnerRead';
import { lectureProgressModuleIdentity, type LectureProgress } from '@/pages/learner/attendance/lectureProgress';

export type LectureProgressSummary = {
  programme: LectureProgress;
  modules: { moduleIds: string[]; progress: LectureProgress }[];
};

const url = (kind: LearnerKind, id: string) => `/learner_api/attendance/${kind}/${id}/progress/`;
export const peekLectureProgress = (kind: LearnerKind, id: string) => peekLearnerJson<LectureProgressSummary>(url(kind, id));
export const fetchLectureProgress = (kind: LearnerKind, id: string, signal?: AbortSignal, fresh = false) =>
  readLearnerJson<LectureProgressSummary>(url(kind, id), { ttlMs: 30_000, signal, revalidate: fresh });

export function summaryModuleProgress(summary: LectureProgressSummary, module: { id: string; title: string; moduleId?: string | null }): LectureProgress | null {
  const identity = lectureProgressModuleIdentity(module);
  return summary.modules.find(group => group.moduleIds.includes(identity))?.progress ?? null;
}
