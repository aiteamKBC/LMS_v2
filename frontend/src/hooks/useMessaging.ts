import { useEffect, useState, useSyncExternalStore } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from './useAuth';
import { useCoachIdentity } from './useCoachIdentity';
import { fetchChatAccess } from '@/api/messaging';
import { COACH_MESSAGING_ENABLED, LEARNER_MESSAGING_ENABLED } from '@/lib/featureFlags';
import { onOpenChat } from '@/lib/chatAlerts';
import { chatSettings, subscribeChatSettings } from '@/lib/chatSettings';
import { connectMessaging, messagingState, subscribeMessaging } from '@/lib/messagingStore';

/** `private`: not this person's own messages. `closed`: theirs, but the chat is not open to them yet. */
export type ChatAccess = 'private' | 'checking' | 'open' | 'closed' | 'failed';

// Asked once for each sign-in, however many menus and pages need it.
const answers = new Map<string, ChatAccess>();
const asking = new Map<string, Promise<ChatAccess>>();
function askAccess(accountId: string) {
  let answer = asking.get(accountId);
  if (!answer) {
    answer = fetchChatAccess().then((open): ChatAccess => {
      answers.set(accountId, open ? 'open' : 'closed');
      return open ? 'open' : 'closed';
    }, (): ChatAccess => { asking.delete(accountId); return 'failed'; }); // the next page asks again
    asking.set(accountId, answer);
  }
  return answer;
}

function useChatAccess(mine: boolean): ChatAccess {
  const { auth } = useAuth();
  const accountId = mine && auth.account ? String(auth.account.id) : '';
  const [latest, setLatest] = useState<{ accountId: string; access: ChatAccess } | null>(null);
  useEffect(() => {
    if (!accountId || answers.has(accountId)) return;
    let current = true;
    void askAccess(accountId).then(access => { if (current) setLatest({ accountId, access }); });
    return () => { current = false; };
  }, [accountId]);
  if (!accountId) return 'private';
  return answers.get(accountId) ?? (latest?.accountId === accountId ? latest.access : 'checking');
}

/**
 * Whether this person has coach messages of their own. An administrator viewing
 * a coach's workspace does not: these conversations are the coach's.
 */
export function useCoachChat(): ChatAccess {
  const { auth } = useAuth();
  const coach = useCoachIdentity();
  return useChatAccess(COACH_MESSAGING_ENABLED && coach.hasCoachAccess && !coach.isViewingAsCoach
    && auth.account?.access !== 'super-admin');
}

/** Only the learner's own sign-in. Staff looking at a learner's workspace have no messages there. */
export function useLearnerChat(): ChatAccess {
  const { auth } = useAuth();
  return useChatAccess(LEARNER_MESSAGING_ENABLED && auth.account?.role === 'learner');
}

/** Live conversations for the signed-in coach or learner, connected while mounted. */
export function useMessaging() {
  const { auth } = useAuth();
  const accountId = auth.account?.id;
  useEffect(() => (accountId ? connectMessaging(String(accountId)) : undefined), [accountId]);
  const navigate = useNavigate();
  const page = auth.account?.role === 'learner' ? '/learner/messages' : '/coach/messages';
  useEffect(() => onOpenChat(key => navigate(`${page}?chat=${encodeURIComponent(key)}`), true), [navigate, page]);
  return useSyncExternalStore(subscribeMessaging, messagingState);
}

export const useChatSettings = () => useSyncExternalStore(subscribeChatSettings, chatSettings);
