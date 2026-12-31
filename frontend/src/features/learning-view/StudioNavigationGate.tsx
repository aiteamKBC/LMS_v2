import type { ReactNode } from 'react';
import { useAuth } from '@/hooks/useAuth';
import { studioLearnerIdentity, type StudioLearnerIdentity } from '../studio/learning/useStudioLearning';
import { useStudioEligibility } from './useStudioEligibility';

/** Learner navigation uses the signed-in identity, never a preview URL or saved view. */
export function StudioNavigationGate({ children }: { children: ReactNode }) {
  const { auth } = useAuth();
  const identity = studioLearnerIdentity(auth?.account);
  if (!identity) return null;
  return <EligibleNavigation key={`${auth.account?.id}:${identity.kind}:${identity.id}`} identity={identity}>
    {children}
  </EligibleNavigation>;
}

function EligibleNavigation({ identity, children }: { identity: StudioLearnerIdentity; children: ReactNode }) {
  const result = useStudioEligibility(identity);
  if (result.loading || result.isFetching || result.error || !result.data?.eligible) return null;
  return children;
}
