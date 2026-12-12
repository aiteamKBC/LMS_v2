type ReviewHistoryGuard = (event: PopStateEvent) => void;
let activeGuard: ReviewHistoryGuard | null = null;
let installed = false;

const intercept = (event: PopStateEvent) => activeGuard?.(event);

/**
 * Install before BrowserRouter subscribes to popstate. On a real Window,
 * a later capture listener can run after the router and lose the mounted form.
 * This listener does nothing unless an editable Coach review registers a guard.
 * It performs no data reads, writes or background work.
 */
export function installReviewHistoryGuard() {
  if (installed || typeof window === 'undefined') return;
  window.addEventListener('popstate', intercept, true);
  installed = true;
}

export function registerReviewHistoryGuard(guard: ReviewHistoryGuard) {
  installReviewHistoryGuard();
  activeGuard = guard;
  return () => { if (activeGuard === guard) activeGuard = null; };
}

if (import.meta.hot) {
  import.meta.hot.dispose(() => {
    if (installed) window.removeEventListener('popstate', intercept, true);
    activeGuard = null;
    installed = false;
  });
}
