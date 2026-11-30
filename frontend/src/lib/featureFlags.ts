/**
 * Frontend feature flags.
 *
 * Single source of truth for switching whole subsystems on/off in the UI.
 */

/**
 * Learner feedback workspace.
 *
 * All assigned feedback types are available locally and in production.
 * Publication, assignment, availability dates and ownership stay API-enforced.
 */
export const LEARNER_FEEDBACK_ENABLED = true;

/** Release assigned Live Sessions Feedback in production as well as locally. */
export const LEARNER_POST_LECTURE_FEEDBACK_ENABLED = true;
