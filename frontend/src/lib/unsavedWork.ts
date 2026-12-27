// ============================================================================
// Unsaved-work guard.
//
// The workspace chrome (its Back button) sits *above* the page that owns the
// unsaved input, so it cannot know whether leaving would throw work away. The
// page registers a guard here while it holds unsaved work; the chrome asks
// this module on the way out and lets the guard decide.
//
// Only one page is on screen at a time, so a single registration is enough.
// ============================================================================

/**
 * Asked to leave, a guard either takes over -- showing its own confirmation
 * and running `proceed` once the user confirms -- and returns `true`, or
 * declines (nothing to lose) and returns `false` so the caller navigates
 * normally.
 */
export type UnsavedWorkGuard = (proceed: () => void) => boolean;

let activeGuard: UnsavedWorkGuard | null = null;

/** Registers `guard` and returns the matching unregister function. */
export function registerUnsavedWorkGuard(guard: UnsavedWorkGuard) {
  activeGuard = guard;
  return () => {
    // Only clear our own registration: a page that mounts before the previous
    // one has finished unmounting must keep the guard it just installed.
    if (activeGuard === guard) activeGuard = null;
  };
}

/**
 * Offers `proceed` to the registered guard. Returns `true` when the guard
 * intercepted the request -- the caller must not navigate, the guard will --
 * and `false` when there is nothing unsaved and the caller should continue.
 */
export function guardUnsavedWork(proceed: () => void) {
  return activeGuard ? activeGuard(proceed) : false;
}
