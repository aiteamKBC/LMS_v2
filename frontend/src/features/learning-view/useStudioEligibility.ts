import { useEffect } from 'react';
import type { LearnerKind } from '@/api/learnerDetail';
import { readLearnerJson } from '@/api/learnerRead';
import { useLiveLearnerRead } from '@/hooks/useLiveLearnerRead';
import type { StudioLearnerIdentity } from '../studio/learning/useStudioLearning';

type Eligibility = { eligible: false; moduleId: null } | { eligible: true; moduleId: string };
const peek = () => undefined;
async function readEligibility(kind: LearnerKind, id: string, signal?: AbortSignal) {
  const result = await readLearnerJson<Eligibility>(`/learner_api/studio/${kind}/${encodeURIComponent(id)}/eligibility/`,
    { signal, ttlMs: 0, force: true });
  if (!result || (result.eligible !== true && result.eligible !== false)
      || (result.eligible ? typeof result.moduleId !== 'string' || !result.moduleId : result.moduleId !== null)) {
    throw new Error('Could not verify Studio eligibility. Please try again.');
  }
  return result;
}

/** Use the server's current-module rule for both navigation and route access. */
export function useStudioEligibility(identity: StudioLearnerIdentity | null) {
  const result = useLiveLearnerRead<Eligibility>(identity?.kind, identity?.id, !!identity, readEligibility, peek);
  const refreshEligibility = result.refresh;
  useEffect(() => {
    const refresh = () => { if (document.visibilityState === 'visible') refreshEligibility(); };
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => { window.removeEventListener('focus', refresh); document.removeEventListener('visibilitychange', refresh); };
  }, [refreshEligibility]);
  return result;
}
