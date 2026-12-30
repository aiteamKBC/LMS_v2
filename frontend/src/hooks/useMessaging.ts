import { useEffect, useSyncExternalStore } from 'react';
import { useAuth } from './useAuth';
import { useCoachIdentity } from './useCoachIdentity';
import { COACH_MESSAGING_ENABLED, LEARNER_MESSAGING_ENABLED } from '@/lib/featureFlags';
import { connectMessaging, messagingState, subscribeMessaging } from '@/lib/messagingStore';

/**
 * Whether this person has coach messages of their own. An administrator viewing
 * a coach's workspace does not: these conversations are the coach's.
 */
export function useHasCoachMessages(): boolean {
  const { auth } = useAuth();
  const coach = useCoachIdentity();
  return COACH_MESSAGING_ENABLED && coach.hasCoachAccess && !coach.isViewingAsCoach
    && auth.account?.access !== 'super-admin';
}

/** Only the learner's own sign-in. Staff looking at a learner's workspace have no messages there. */
export function useHasLearnerMessages(): boolean {
  const { auth } = useAuth();
  return LEARNER_MESSAGING_ENABLED && auth.account?.role === 'learner';
}

/** Live conversations for the signed-in coach or learner, connected while mounted. */
export function useMessaging() {
  const { auth } = useAuth();
  const accountId = auth.account?.id;
  useEffect(() => (accountId ? connectMessaging(String(accountId)) : undefined), [accountId]);
  return useSyncExternalStore(subscribeMessaging, messagingState);
}
