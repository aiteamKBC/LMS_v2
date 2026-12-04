import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { registerUnsavedWorkGuard } from '@/lib/unsavedWork';

type LeaveAction = () => void;

export interface UnsavedReviewGuard {
  /** True while a leave is waiting for the coach's answer. */
  leavePending: boolean;
  /**
   * Routes one of the review's own exits (Back, Cancel, the modal's close
   * control) through the confirmation. With nothing unsaved it simply runs.
   */
  requestLeave: (leave: LeaveAction) => void;
  /** Carries out the leave the coach asked for. */
  confirmLeave: () => void;
  /** Keeps the coach on the review with their answers intact. */
  cancelLeave: () => void;
}

/**
 * Holds unsaved review answers on screen until the coach decides what happens
 * to them. Every way out is routed through one confirmation:
 *
 *  - the review's own Back/Cancel/close controls, through `requestLeave`;
 *  - the workspace Back button, through the shared unsaved-work guard;
 *  - the browser's Back/Forward, through `popstate` (also what the workspace
 *    Back button triggers when there is a previous entry to return to);
 *  - in-app links such as the sidebar, through a capture-phase click;
 *  - a reload or tab close, through `beforeunload`, which only the browser
 *    itself can word.
 */
export function useUnsavedReviewGuard(active: boolean): UnsavedReviewGuard {
  const navigate = useNavigate();
  const [pendingLeave, setPendingLeave] = useState<{ run: LeaveAction } | null>(null);
  const activeRef = useRef(active);
  // A leave the coach has already confirmed must pass straight through this
  // same guard -- it replays the navigation that was intercepted.
  const leavingRef = useRef(false);
  const historyIndexRef = useRef<number | null>(null);

  useEffect(() => { activeRef.current = active; }, [active]);
  useEffect(() => {
    const index = (window.history.state as { idx?: number } | null)?.idx;
    historyIndexRef.current = typeof index === 'number' ? index : null;
  }, []);

  const requestLeave = useCallback((leave: LeaveAction) => {
    if (!activeRef.current || leavingRef.current) {
      leave();
      return;
    }
    setPendingLeave({ run: leave });
  }, []);

  const cancelLeave = useCallback(() => setPendingLeave(null), []);

  const confirmLeave = useCallback(() => {
    const leave = pendingLeave?.run;
    setPendingLeave(null);
    if (!leave) return;
    leavingRef.current = true;
    leave();
  }, [pendingLeave]);

  // The workspace Back button navigates from outside this page.
  useEffect(() => registerUnsavedWorkGuard(proceed => {
    if (!activeRef.current || leavingRef.current) return false;
    setPendingLeave({ run: proceed });
    return true;
  }), []);

  useEffect(() => {
    const warnBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!activeRef.current || leavingRef.current) return;
      event.preventDefault();
      event.returnValue = '';
    };

    const interceptHistory = (event: PopStateEvent) => {
      if (!activeRef.current || leavingRef.current) return;
      const accepted = historyIndexRef.current;
      const next = (event.state as { idx?: number } | null)?.idx;
      if (typeof accepted !== 'number' || typeof next !== 'number' || accepted === next) return;
      // Put the review back on screen before asking, then replay the same
      // jump once the coach confirms. Nothing else may react to this entry.
      event.stopImmediatePropagation();
      const steps = next - accepted;
      window.history.go(-steps);
      setPendingLeave({ run: () => window.history.go(steps) });
    };

    const interceptLink = (event: MouseEvent) => {
      if (!activeRef.current || leavingRef.current || event.defaultPrevented) return;
      // Leave the browser's own "open elsewhere" gestures alone -- they do not
      // take the review off screen.
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const link = event.target instanceof Element ? event.target.closest<HTMLAnchorElement>('a[href]') : null;
      if (!link || link.hasAttribute('download')) return;
      if (link.target && link.target !== '_self') return;
      const destination = new URL(link.href, window.location.href);
      if (destination.origin !== window.location.origin) return;
      const route = `${destination.pathname}${destination.search}${destination.hash}`;
      if (`${destination.pathname}${destination.search}` === `${window.location.pathname}${window.location.search}`) return;
      event.preventDefault();
      event.stopPropagation();
      setPendingLeave({ run: () => navigate(route) });
    };

    window.addEventListener('beforeunload', warnBeforeUnload);
    window.addEventListener('popstate', interceptHistory, true);
    document.addEventListener('click', interceptLink, true);
    return () => {
      window.removeEventListener('beforeunload', warnBeforeUnload);
      window.removeEventListener('popstate', interceptHistory, true);
      document.removeEventListener('click', interceptLink, true);
    };
  }, [navigate]);

  return { leavePending: pendingLeave !== null, requestLeave, confirmLeave, cancelLeave };
}
