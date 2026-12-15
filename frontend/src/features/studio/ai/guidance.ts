import { createContext, useContext, useLayoutEffect, useRef } from 'react';
import type { PlatformReply } from './platformKnowledge';
export { highlightGuidanceTarget } from './spotlight';

export type GuidanceWorkflow = 'assignment' | 'monthly-logs' | 'book-mcm' | 'progress-reviews' | 'reading' | 'conversation' | 'quiz' | 'certificate';
export type GuidanceAction = { target: string; label: string; instruction: string; enabled?: boolean; required?: boolean };
/** Deliberately excludes answers, field values, filenames, HTML, question text and server error text. */
export type GuidanceScreen = {
  workflow: GuidanceWorkflow; page: string; step: string; state: 'loading' | 'available' | 'blocked' | 'complete' | 'readonly';
  dialog?: string; host?: string; priority?: number;
  actions: GuidanceAction[]; next?: string; leave?: string; errors?: string[];
};
export type Registration = GuidanceScreen & { routeKey: string };
type GuidanceContextValue = {
  register: (id: string, screen: Registration | null) => void;
  inScope: boolean; externalAllowed: boolean; routeKey: string; route: string; page: string; screens: Registration[];
  workflow: GuidanceWorkflow | null; start: (workflow: GuidanceWorkflow) => void; stop: () => void;
};
export const GuidanceContext = createContext<GuidanceContextValue | null>(null);

/** Only explicitly registered IDs are used. Never inspect DOM text or form values. */
export function guidanceTarget(id: string): HTMLElement | null {
  if (!/^[a-z0-9-]+$/.test(id)) return null;
  return [...document.querySelectorAll<HTMLElement>(`[data-studio-guide="${id}"]`)].find(node => {
    if (node.closest('[hidden], [aria-hidden="true"], [inert]') || node.matches(':disabled, [aria-disabled="true"]')) return false;
    for (let current: HTMLElement | null = node; current; current = current.parentElement) {
      if (current.tagName === 'DIALOG' && !current.hasAttribute('open')) return false;
      const style = getComputedStyle(current);
      if (style.display === 'none' || style.visibility === 'hidden') return false;
    }
    return true;
  }) ?? null;
}

const names: Record<GuidanceWorkflow, string> = {
  assignment: 'Monthly Assignment / Monthly Submission', 'monthly-logs': 'Monthly Logs', 'book-mcm': 'Book MCM',
  'progress-reviews': 'Progress Reviews', reading: 'Reading Room', conversation: 'Tutor Conversation', quiz: 'Quizzes', certificate: 'Weekly Certificate',
};
export function workflowIntent(text: string, current: GuidanceWorkflow | null): GuidanceWorkflow | null {
  if (/\b(?:answers?|solutions?|write my|do my|submit for me)\b/i.test(text) && !/\b(?:how|where)\b/i.test(text)) return null;
  if (current && /^(?:next|continue|show me|what next|what do i do next|help me here)[?.! ]*$/i.test(text)) return current;
  if (!/\b(?:how|where|guide|show|help|walk)\b/i.test(text) || /\bhow (?:many|much)\b/i.test(text)) return null;
  if (/\b(?:assignment|assignments|monthly submission|submit my work)\b/i.test(text)) return 'assignment';
  if (/\bmonthly logs?\b/i.test(text)) return 'monthly-logs';
  if (/\b(?:book mcm|mcm|monthly coaching)\b/i.test(text)) return 'book-mcm';
  if (/\bprogress reviews?\b/i.test(text)) return 'progress-reviews';
  if (/\btutor conversation\b/i.test(text)) return 'conversation';
  if (/\breading room\b/i.test(text)) return 'reading';
  if (/\bquizz?(?:es)?\b/i.test(text)) return 'quiz';
  if (/\b(?:weekly certificate|certificate)\b/i.test(text)) return 'certificate';
  return null;
}

export function useScreenGuidance() {
  const context = useContext(GuidanceContext);
  const workflow = context?.workflow;
  const screen = context?.screens.find(item => item.workflow === workflow);
  const top = context?.screens[0];
  const currentScreen = top?.dialog ? top : screen && (screen.page === top?.page || (screen.priority ?? 0) >= (top?.priority ?? 0)) ? screen : top;
  // An active dialog takes precedence over controls behind it, even for another workflow.
  const active = currentScreen && currentScreen !== screen && (currentScreen.dialog || currentScreen.page !== screen?.page) ? currentScreen : screen;
  const next = active?.actions.find(action => action.target === (active.workflow === workflow || (workflow === 'assignment' && active.workflow === 'book-mcm') ? active.next : active.leave));
  const request = (text: string): PlatformReply | null => {
    if (!context) return null;
    const intent = workflowIntent(text, context.workflow);
    if (!intent) return null;
    context.start(intent);
    return { text: `I'll guide you through ${names[intent]}. The current-screen guide below follows your actions. You stay in control of every change.`,
      actions: [], controls: [], platformFeatures: [], screenGuidance: true };
  };
  return { context, currentScreen, active, next, request, title: workflow ? names[workflow] : '' };
}

/** A pending check may temporarily omit next; it does not complete the step. */
export function useGuidanceHighlight(guide: ReturnType<typeof useScreenGuidance>) {
  const cleanup = useRef<(() => void) | null>(null);
  const previousTarget = useRef<string | undefined>(undefined);
  const complete = guide.active?.state === 'complete';
  useLayoutEffect(() => () => cleanup.current?.(), [guide.active?.step, guide.active?.page,
    guide.active?.dialog, complete, guide.context?.workflow, guide.context?.routeKey]);
  useLayoutEffect(() => {
    const next = guide.next?.target;
    if (!next) return;
    if (previousTarget.current && previousTarget.current !== next) cleanup.current?.();
    previousTarget.current = next;
  }, [guide.next?.target]);
  return cleanup;
}

/** Canonical audio uses the generic noun "activity"; the registered Studio host supplies its identity. */
export function useActivityGuidanceWorkflow(noun: string): 'quiz' | 'reading' | 'conversation' | null {
  const context = useContext(GuidanceContext);
  if (noun === 'quiz') return 'quiz';
  if (noun === 'reading') return 'reading';
  return context?.workflow === 'conversation' && context.screens.some(screen => screen.workflow === 'conversation') ? 'conversation' : null;
}
