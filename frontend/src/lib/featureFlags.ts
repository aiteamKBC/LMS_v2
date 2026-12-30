/**
 * Frontend feature flags.
 *
 * Single source of truth for switching whole subsystems on/off in the UI.
 */

/**
 * Chat / Messages subsystem.
 *
 * DISABLED 2026-09-02. The chat backend is known-broken and deliberately turned
 * off (security audit finding A10 — an unauthenticated identity bootstrap). This
 * flag removes every chat entry point from the UI: the "Messages" sidebar items
 * are filtered out (see mocks/navigation.ts) and the /messages and
 * /learner/messages routes redirect away (see router/config.tsx).
 *
 * To re-enable chat, flip this one constant to `true`. Do NOT re-enable without
 * the backend rebuild described in SECURITY_AUDIT.md (A18) — turning the UI back
 * on against the current backend reopens A10.
 */
export const CHAT_ENABLED = false;

/**
 * Coach messages (/coach/messages) and reported messages, on the separate `backend/messaging` API.
 *
 * Off unless the site is built with VITE_COACH_MESSAGING=true, so a trial site
 * can have it before production. The server must also have MESSAGING_ENABLED.
 */
export const COACH_MESSAGING_ENABLED = import.meta.env.VITE_COACH_MESSAGING === 'true';

/**
 * Learner messages (/learner/messages) on the same API as coach messages, never the old chat.
 * Off unless the site is built with VITE_LEARNER_MESSAGING=true. The server must also have MESSAGING_ENABLED.
 */
export const LEARNER_MESSAGING_ENABLED = import.meta.env.VITE_LEARNER_MESSAGING === 'true';

/**
 * Learner feedback workspace.
 *
 * All assigned feedback types are available locally and in production.
 * Publication, assignment, availability dates and ownership stay API-enforced.
 */
export const LEARNER_FEEDBACK_ENABLED = true;

/** Release assigned Live Sessions Feedback in production as well as locally. */
export const LEARNER_POST_LECTURE_FEEDBACK_ENABLED = true;

/**
 * Group checks (/users/group-checks) for enrolment staff. Off unless the site is
 * built with VITE_GROUP_CHECKS=true. The server must also have GROUP_CHECKS_ENABLED.
 */
export const GROUP_CHECKS_ENABLED = import.meta.env.VITE_GROUP_CHECKS === 'true';
