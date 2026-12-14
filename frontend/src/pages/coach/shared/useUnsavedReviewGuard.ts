import { useCallback, useContext, useEffect, useRef, useState } from 'react';
import { UNSAFE_LocationContext, UNSAFE_NavigationContext } from 'react-router-dom';
import { registerReviewHistoryGuard } from '@/lib/reviewHistoryGuard';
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
 *  - in-app navigation and the workspace Back button, through the navigator;
 *  - the browser's Back/Forward, through `popstate` (also what the workspace
 *    Back button triggers when there is a previous entry to return to);
 *  - in-app links such as the sidebar, through a capture-phase click;
 *  - a reload or tab close, through `beforeunload`, which only the browser
 *    itself can word.
 */
export function useUnsavedReviewGuard(active: boolean): UnsavedReviewGuard {
  const location = useContext(UNSAFE_LocationContext)?.location;
  const navigator = useContext(UNSAFE_NavigationContext)?.navigator;
  const [pendingLeave, setPendingLeave] = useState<{ run: LeaveAction } | null>(null);
  const activeRef = useRef(active);
  const locationRef = useRef(location);
  // A leave the coach has already confirmed must pass straight through this
  // same guard -- it replays the navigation that was intercepted.
  const leavingRef = useRef(false);
  const historyIndexRef = useRef<number | null>(null);
  const restoringHistoryRef = useRef<LeaveAction | null>(null);

  locationRef.current = location;
  activeRef.current = active;
  useEffect(() => {
    const index = (window.history.state as { idx?: number } | null)?.idx;
    historyIndexRef.current = typeof index === 'number' ? index : null;
    leavingRef.current = false;
  }, [location]);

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

  // BrowserRouter does not expose a navigation blocker. Its navigator is the
  // common path for links and calls to navigate(), including navigation from
  // buttons elsewhere in the workspace.
  useEffect(() => {
    if (!navigator) return;
    const push = navigator.push;
    const replace = navigator.replace;
    const go = navigator.go;
    const staysOnReview = (to: Parameters<typeof push>[0]) => {
      const destination = new URL(navigator.createHref(to), window.location.href);
      const current = locationRef.current || window.location;
      return destination.pathname === current.pathname && destination.search === current.search;
    };
    navigator.push = (to, state, options) => {
      if (staysOnReview(to)) { push(to, state, options); return; }
      requestLeave(() => push(to, state, options));
    };
    navigator.replace = (to, state, options) => {
      if (staysOnReview(to)) { replace(to, state, options); return; }
      requestLeave(() => replace(to, state, options));
    };
    navigator.go = delta => {
      if (delta === 0) { go(delta); return; }
      requestLeave(() => go(delta));
    };
    const guardedPush = navigator.push;
    const guardedReplace = navigator.replace;
    const guardedGo = navigator.go;
    return () => {
      if (navigator.push === guardedPush) navigator.push = push;
      if (navigator.replace === guardedReplace) navigator.replace = replace;
      if (navigator.go === guardedGo) navigator.go = go;
    };
  }, [navigator, requestLeave]);

  useEffect(() => {
    const warnBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!activeRef.current || leavingRef.current) return;
      event.preventDefault();
      event.returnValue = '';
    };

    const interceptHistory = (event: PopStateEvent) => {
      if (restoringHistoryRef.current) {
        event.stopImmediatePropagation();
        const leave = restoringHistoryRef.current;
        restoringHistoryRef.current = null;
        setPendingLeave({ run: leave });
        return;
      }
      if (!activeRef.current || leavingRef.current) return;
      const accepted = historyIndexRef.current;
      const next = (event.state as { idx?: number } | null)?.idx;
      if (typeof accepted === 'number' && accepted === next) return;
      // Put the review back on screen before asking, then replay the same
      // jump once the coach confirms. An older entry may not have a router
      // index (for example, when the review was opened through a full load).
      event.stopImmediatePropagation();
      const steps = typeof accepted === 'number' && typeof next === 'number' ? next - accepted : -1;
      restoringHistoryRef.current = () => window.history.go(steps);
      window.history.go(-steps);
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
      const current = locationRef.current || window.location;
      if (destination.pathname === current.pathname && destination.search === current.search) return;
      event.preventDefault();
      event.stopPropagation();
      setPendingLeave({ run: () => link.click() });
    };

    window.addEventListener('beforeunload', warnBeforeUnload);
    const unregisterHistoryGuard = registerReviewHistoryGuard(interceptHistory);
    document.addEventListener('click', interceptLink, true);
    return () => {
      window.removeEventListener('beforeunload', warnBeforeUnload);
      unregisterHistoryGuard();
      document.removeEventListener('click', interceptLink, true);
    };
  }, []);

  return { leavePending: pendingLeave !== null, requestLeave, confirmLeave, cancelLeave };
}
