import { useEffect, useState, useSyncExternalStore } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from './useAuth';
import { useCoachIdentity } from './useCoachIdentity';
import type { SidebarNavItem } from '@/components/feature/Sidebar';
import { fetchChatAccess } from '@/api/messaging';
import { COACH_MESSAGING_ENABLED, LEARNER_MESSAGING_ENABLED } from '@/lib/featureFlags';
import { onOpenChat } from '@/lib/chatAlerts';
import { chatSettings, subscribeChatSettings } from '@/lib/chatSettings';
import { connectMessaging, messagingState, subscribeMessaging } from '@/lib/messagingStore';

/** `private`: not this person's own messages. `closed`: theirs, but the chat is not open to them yet. */
export type ChatAccess = 'private' | 'checking' | 'open' | 'closed' | 'failed';

// Asked once for each sign-in, however many menus and pages need it.
interface Answer { access: ChatAccess; reviewer: boolean; files: boolean }
const answers = new Map<string, Answer>();
const asking = new Map<string, Promise<Answer>>();
function askAccess(accountId: string) {
  let answer = asking.get(accountId);
  if (!answer) {
    answer = fetchChatAccess().then(({ open, reviewer, files }): Answer => {
      const known: Answer = { access: open ? 'open' : 'closed', reviewer, files: Boolean(files) };
      answers.set(accountId, known);
      return known;
    }, (): Answer => { asking.delete(accountId); return { access: 'failed', reviewer: false, files: false }; }); // the next page asks again
    asking.set(accountId, answer);
  }
  return answer;
}

const PRIVATE: Answer = { access: 'private', reviewer: false, files: false };
const CHECKING: Answer = { access: 'checking', reviewer: false, files: false };

/** Asks only when `mine`. */
function useAnswer(mine: boolean): Answer {
  const { auth } = useAuth();
  const accountId = mine && auth.account ? String(auth.account.id) : '';
  const [latest, setLatest] = useState<{ accountId: string; answer: Answer } | null>(null);
  useEffect(() => {
    if (!accountId || answers.has(accountId)) return;
    let current = true;
    void askAccess(accountId).then(answer => { if (current) setLatest({ accountId, answer }); });
    return () => { current = false; };
  }, [accountId]);
  if (!accountId) return PRIVATE;
  return answers.get(accountId) ?? (latest?.accountId === accountId ? latest.answer : CHECKING);
}

/** Whether documents can be sent in the chat. Off on the server until uploaded files are scanned. */
export const useChatFiles = () => useAnswer(true).files;

const NO_LINKS: SidebarNavItem[] = [];
const REVIEWER_LINKS: SidebarNavItem[] = [{ id: 'message-reports', label: 'Message reports', icon: 'ri-flag-line', href: '/safeguarding/message-reports' }];

/** An extra link in any staff menu, for those named on the server to review reported messages. It refuses everybody else. */
export function useReviewerLinks(): SidebarNavItem[] {
  const { auth } = useAuth();
  const staff = ['staff', 'admin'].includes(auth.account?.role ?? '');
  return useAnswer(COACH_MESSAGING_ENABLED && staff).reviewer ? REVIEWER_LINKS : NO_LINKS;
}

/**
 * Whether this person has coach messages of their own. An administrator viewing
 * a coach's workspace does not: these conversations are the coach's.
 */
export function useCoachChat(): ChatAccess {
  const { auth } = useAuth();
  const coach = useCoachIdentity();
  return useAnswer(COACH_MESSAGING_ENABLED && coach.hasCoachAccess && !coach.isViewingAsCoach
    && auth.account?.access !== 'super-admin').access;
}

/** Only the learner's own sign-in. Staff looking at a learner's workspace have no messages there. */
export function useLearnerChat(): ChatAccess {
  const { auth } = useAuth();
  return useAnswer(LEARNER_MESSAGING_ENABLED && auth.account?.role === 'learner').access;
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
