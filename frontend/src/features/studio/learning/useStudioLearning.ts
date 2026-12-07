import { useLearnerSummaryParam } from '@/hooks/useLearnerSummaryParam';
import { useWeeklyLearning, useWeeklyLearningWeek } from '@/hooks/useWeeklyLearning';
import { useWebPointPlan } from '@/hooks/useWebPointPlan';
import { useAuth } from '@/hooks/useAuth';
import type { LearnerKind } from '@/api/learnerDetail';

export interface StudioLearnerIdentity {
  kind: LearnerKind;
  id: string;
}

export function studioLearnerIdentity(account: ReturnType<typeof useAuth>['auth']['account']): StudioLearnerIdentity | null {
  if (account?.role !== 'learner' || account.subjectId == null) return null;
  const kind = account.learnerType === 'commercial' || account.learnerType === 'apprenticeship'
    ? account.learnerType
    : null;
  const id = String(account.subjectId);
  return kind && /^[1-9]\d*$/.test(id) ? { kind, id } : null;
}

export function useStudioLearning() {
  const { auth } = useAuth();
  const identity = studioLearnerIdentity(auth.account);
  const summary = useLearnerSummaryParam(identity?.kind, identity?.id);
  const weekly = useWeeklyLearning(
    identity?.kind ?? null,
    identity?.id,
    !!identity,
    null,
    true,
    true,
    true,
  );
  const points = useWebPointPlan(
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
