import { useContext, useEffect, useLayoutEffect, useMemo, useRef } from 'react';
import { useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import { AuthContext } from '@/hooks/useAuth.helpers';
import { useUnsavedReviewGuard } from '@/pages/coach/shared/useUnsavedReviewGuard';

type Fields = Record<string, string | number | null | undefined>;
type NavigationOptions = {
  replace?: boolean;
  overlay?: boolean;
  privateFilters?: Record<string, string>;
};

export function positiveId(value: string | null) {
  return value && /^[1-9]\d*$/.test(value) && Number.isSafeInteger(Number(value)) ? Number(value) : null;
}

/** Keep names and free text out of URLs, while restoring them with the history entry. */
export function useFeedbackNavigation() {
  const location = useLocation();
  const navigate = useNavigate();
  const params = useMemo(() => new URLSearchParams(location.search), [location.search]);
  const account = useContext(AuthContext)?.auth.account?.id;
  const privateFilters: Record<string, string> = location.state?.feedbackAccount === account
    ? location.state?.feedbackFilters ?? {} : {};
  const change = (fields: Fields, options: NavigationOptions = {}) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(fields)) {
      if (value == null || value === '') next.delete(key);
      else next.set(key, String(value));
    }
    if (next.toString() === params.toString() && !options.privateFilters) return;
    navigate({ pathname: location.pathname, search: next.toString(), hash: location.hash }, {
      replace: options.replace,
      preventScrollReset: true,
      state: {
        ...location.state,
        feedbackOverlay: options.overlay ?? location.state?.feedbackOverlay,
        feedbackAccount: account,
        feedbackFilters: { ...privateFilters, ...options.privateFilters },
      },
    });
  };
  const open = (fields: Fields) => change(fields, { overlay: true });
  const remember = (values: Record<string, string>) => change({}, { replace: true, privateFilters: values });
  return { params, change, open, privateFilters, remember };
}

/** Keep browser Back and the dialog's own close control on the same history step. */
export function useFeedbackOverlay(active: boolean, ...keys: string[]) {
  const { pathname, search, hash, state, key } = useLocation();
  const navigate = useNavigate();
  const parent = new URLSearchParams(search);
  for (const field of keys) parent.delete(field);
  const parentSearch = parent.toString();
  const seeded = useRef(false);
  const currentEntry = useRef<string | null>(null);

  useLayoutEffect(() => {
    currentEntry.current = key;
    return () => { currentEntry.current = null; };
  }, [key]);

  useEffect(() => {
    // Only a fresh, pasted URL lacks a parent. Preserve existing history on
    // reload, Forward and entry from a different report (e.g. Analytics).
    if (!active || key !== 'default' || state?.feedbackOverlay || seeded.current) return;
    seeded.current = true;
    navigate({ pathname, search: parentSearch, hash }, { replace: true, state, preventScrollReset: true });
    navigate({ pathname, search, hash }, { state: { ...state, feedbackOverlay: true }, preventScrollReset: true });
  }, [active, key, pathname, search, parentSearch, hash, state, navigate]);

  return () => {
    // An async assignment can finish after the user already went back.
    if (!active || currentEntry.current !== key) return;
    if (state?.feedbackOverlay) navigate(-1);
    else navigate({ pathname, search: parentSearch, hash }, { replace: true, state, preventScrollReset: true });
  };
}

/** Mount only while there is unsaved work so browser Back and the close control agree. */
export function FeedbackLeaveGuard({ busy, message }: { busy: boolean; message: string }) {
  const { leavePending, requestLeave, confirmLeave, cancelLeave } = useUnsavedReviewGuard(true);
  const confirmed = useRef(false);
  // Some browsers let BrowserRouter commit a Back navigation before a later
  // popstate listener runs. Pause that traversal before the dialog unmounts.
  // The shared guard still handles router controls, reload and older browsers.
  useEffect(() => {
    const navigation = (window as Window & {
      navigation?: EventTarget & { currentEntry?: { index: number } };
    }).navigation;
    if (!navigation) return;
    const onNavigate = (event: Event) => {
      const { navigationType, destination } = event as Event & {
        navigationType?: string; destination?: { sameDocument: boolean; index: number };
      };
      if (confirmed.current || event.defaultPrevented || !event.cancelable || navigationType !== 'traverse'
          || !destination?.sameDocument || !navigation.currentEntry) return;
      const delta = destination.index - navigation.currentEntry.index;
      if (!delta) return;
      event.preventDefault();
      requestLeave(() => window.history.go(delta));
    };
    navigation.addEventListener('navigate', onNavigate);
    return () => navigation.removeEventListener('navigate', onNavigate);
  }, [requestLeave]);
  useEffect(() => {
    if (!leavePending) return;
    if (!busy && window.confirm(message)) {
      confirmed.current = true;
      confirmLeave();
    } else cancelLeave();
  }, [busy, message, leavePending, confirmLeave, cancelLeave]);
  return null;
}

// The workspace and its tables scroll independently of the browser window.
// Store only coordinates, bounded to recent history entries, never form data.
const scrollPositions = new Map<string, { top: number; left: number; workspaceTop?: number }>();
export function useFeedbackScroll<T extends HTMLElement>(area: string, ready = true) {
  const { key } = useLocation();
  const navigation = useNavigationType();
  const ref = useRef<T>(null);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!ready || !element) return;
    const workspace = element.closest<HTMLElement>('.workspace-main');
    const entry = area + ':' + key;
    const saved = scrollPositions.get(entry);
    if (navigation === 'POP' && saved) {
      element.scrollTop = saved.top;
      element.scrollLeft = saved.left;
      if (workspace && saved.workspaceTop != null) workspace.scrollTop = saved.workspaceTop;
    }
    return () => {
      scrollPositions.set(entry, { top: element.scrollTop, left: element.scrollLeft, workspaceTop: workspace?.scrollTop });
      if (scrollPositions.size > 50) scrollPositions.delete(scrollPositions.keys().next().value!);
    };
  }, [area, ready, key, navigation]);
  return ref;
}
