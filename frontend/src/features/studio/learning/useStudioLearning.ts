import { useLearnerSummaryParam } from '@/hooks/useLearnerSummaryParam';
import { useWeeklyLearning, useWeeklyLearningWeek } from '@/hooks/useWeeklyLearning';
import { useStudioPointPlan } from './useStudioPointPlan';
import { useAuth } from '@/hooks/useAuth';
import { useParams } from 'react-router-dom';
import type { LearnerKind } from '@/api/learnerDetail';

export interface StudioLearnerIdentity {
  kind: LearnerKind;
  id: string;
}

export function studioLearnerIdentity(
  account: ReturnType<typeof useAuth>['auth']['account'],
  preview?: { kind?: string; id?: string },
): StudioLearnerIdentity | null {
  const previewKind = preview?.kind === 'commercial' || preview?.kind === 'apprenticeship' ? preview.kind : null;
  const previewId = preview?.id && /^[1-9]\d*$/.test(preview.id) ? preview.id : null;
  if ((account?.role === 'admin' || account?.role === 'staff') && previewKind && previewId) {
    return { kind: previewKind, id: previewId };
  }
  if (account?.role !== 'learner' || account.subjectId == null) return null;
  const kind = account.learnerType === 'commercial' || account.learnerType === 'apprenticeship'
    ? account.learnerType
    : null;
  const id = String(account.subjectId);
  return kind && /^[1-9]\d*$/.test(id) ? { kind, id } : null;
}

export function useStudioIdentity() {
  const { auth } = useAuth();
  const { kind, learnerId } = useParams<{ kind?: string; learnerId?: string }>();
  return studioLearnerIdentity(auth.account, { kind, id: learnerId });
}

export function useStudioLearning() {
  const identity = useStudioIdentity();
  const { moduleId } = useParams<{ moduleId?: string }>();
  const summary = useLearnerSummaryParam(identity?.kind, identity?.id);
  const weekly = useWeeklyLearning(
    identity?.kind ?? null,
    identity?.id,
    !!identity,
    moduleId ?? null,
    true,
    true,
    true,
  );
  const points = useStudioPointPlan(
    identity?.kind,
    identity?.id,
    !!weekly.real?.weeks.some(week => !!week.weekId),
  );
  return { identity, summary, weekly, points };
}

export function useStudioWeekDetail(
  identity: StudioLearnerIdentity | null,
  moduleId: string | undefined,
  weekId: string | undefined,
  revision: unknown,
) {
  const enabled = !!identity && !!moduleId && !!weekId;
  return useWeeklyLearningWeek(
    identity?.kind ?? 'commercial',
    identity?.id ?? '',
    moduleId ?? null,
    weekId ?? null,
    enabled,
    revision,
  );
}
