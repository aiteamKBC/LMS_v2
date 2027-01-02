import type { ReactNode } from 'react';
import { Link, Navigate, useParams } from 'react-router-dom';
import { useAuth } from '@/hooks/useAuth';
import { useStudioIdentity } from '../studio/learning/useStudioLearning';
import { StudioLoading } from '../studio/shared/StudioLoading';
import { StudioEligibilityContext } from './StudioEligibilityContext';
import { useStudioEligibility } from './useStudioEligibility';

/** Eligibility is refreshed from the server, never inferred from titles or saved view choice. */
export function StudioEligibilityGate({ children }: { children: ReactNode }) {
  const { auth } = useAuth();
  const identity = useStudioIdentity();
  return <Eligibility key={`${auth.account?.id}:${identity?.kind}:${identity?.id}`} identity={identity}>{children}</Eligibility>;
}

function Eligibility({ identity, children }: { identity: ReturnType<typeof useStudioIdentity>; children: ReactNode }) {
  const { moduleId, kind, learnerId } = useParams();
  const result = useStudioEligibility(identity);
  const tab = kind && learnerId ? `/workspace/learner/${kind}/${learnerId}` : '/learner/home';
  const home = kind && learnerId ? `/studio/${kind}/${learnerId}` : '/studio';
  if (!identity || result.error) return <section role="alert" className="space-y-3 p-6">
    <h1 className="text-lg font-semibold">Could not verify Studio access</h1>
    <p>{result.error || 'We could not verify the learner linked to this account.'}</p>
    {identity && <button type="button" onClick={result.refresh} className="rounded-lg border px-4 py-2">Try again</button>}
    <Link to={tab} className="block underline">Continue to Tab View</Link>
  </section>;
  if (result.loading || !result.data) return <StudioLoading label="Checking your current learning module…" />;
  if (!result.data.eligible) return <Navigate to={tab} replace />;
  if (moduleId && moduleId !== result.data.moduleId) return <Navigate to={home} replace />;
  return <StudioEligibilityContext.Provider key={result.data.moduleId} value={result.data.moduleId}>{children}</StudioEligibilityContext.Provider>;
}
