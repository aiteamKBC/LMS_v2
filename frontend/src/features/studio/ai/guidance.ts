import { createContext, useContext } from 'react';
import type { PlatformReply } from './platformKnowledge';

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

/** Geometry only. Keep the guide clear of the target without activating it. */
export function highlightGuidanceTarget(target: HTMLElement): () => void {
  const original = target.getAttribute('tabindex');
  const launcher = document.querySelector<HTMLElement>('.studio-ai-launcher');
  const launcherPosition = launcher ? { left: launcher.style.left, right: launcher.style.right, top: launcher.style.top, bottom: launcher.style.bottom } : null;
  target.classList.add('studio-ai-target'); target.setAttribute('tabindex', '-1');
  const position = () => {
    const guide = document.querySelector<HTMLElement>('.studio-ai-guide');
    if (!guide || !target.isConnected) return;
    const box = target.getBoundingClientRect(), width = guide.offsetWidth, height = guide.offsetHeight;
    const positions = [[window.innerWidth - width - 16, 80], [16, 80], [16, window.innerHeight - height - 16], [window.innerWidth - width - 16, window.innerHeight - height - 116]];
    const choice = positions.find(([x, y]) => x + width + 12 < box.left || x - 12 > box.right || y + height + 12 < box.top || y - 12 > box.bottom);
    if (choice) { guide.style.left = `${choice[0]}px`; guide.style.top = `${choice[1]}px`; guide.style.right = 'auto'; guide.style.bottom = 'auto'; }
    if (launcher && launcherPosition) {
      Object.assign(launcher.style, launcherPosition);
      const button = launcher.getBoundingClientRect(), panel = guide.getBoundingClientRect();
      const clearOf = (x: number, y: number, rect: DOMRect) => x + button.width + 12 < rect.left || x - 12 > rect.right || y + button.height + 12 < rect.top || y - 12 > rect.bottom;
      if (!clearOf(button.left, button.top, box)) {
        const corners = [[16, window.innerHeight - button.height - 20], [16, 80], [window.innerWidth - button.width - 20, 80]];
        const corner = corners.find(([x, y]) => clearOf(x, y, box) && clearOf(x, y, panel));
        if (corner) Object.assign(launcher.style, { left: `${corner[0]}px`, top: `${corner[1]}px`, right: 'auto', bottom: 'auto' });
      }
    }
  };
  const frame = requestAnimationFrame(() => {
    target.focus({ preventScroll: true }); target.scrollIntoView({ behavior: 'instant', block: 'center' }); position();
  });
  // Existing lazy sections can move a footer control after the first frame.
  // Settle once; never keep dragging the learner back as they continue working.
  const settle = window.setTimeout(() => {
    if (!target.isConnected) return;
    const box = target.getBoundingClientRect();
    if (box.top < 0 || box.bottom > window.innerHeight) target.scrollIntoView({ behavior: 'instant', block: 'center' });
    position();
  }, 450);
  window.addEventListener('scroll', position, { passive: true }); window.addEventListener('resize', position);
  const clear = () => {
    cancelAnimationFrame(frame); window.clearTimeout(settle); window.removeEventListener('scroll', position); window.removeEventListener('resize', position);
    target.classList.remove('studio-ai-target'); if (original === null) target.removeAttribute('tabindex'); else target.setAttribute('tabindex', original);
    if (launcher && launcherPosition) Object.assign(launcher.style, launcherPosition);
  };
  const timer = window.setTimeout(clear, 10000);
  return () => { window.clearTimeout(timer); clear(); };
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

/** Canonical audio uses the generic noun "activity"; the registered Studio host supplies its identity. */
export function useActivityGuidanceWorkflow(noun: string): 'quiz' | 'reading' | 'conversation' | null {
  const context = useContext(GuidanceContext);
  if (noun === 'quiz') return 'quiz';
  if (noun === 'reading') return 'reading';
  return context?.workflow === 'conversation' && context.screens.some(screen => screen.workflow === 'conversation') ? 'conversation' : null;
}
