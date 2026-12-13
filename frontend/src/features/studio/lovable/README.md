# Approved Studio presentation

Source: https://picture-perfect-recreation-31.lovable.app/, inspected 11 December 2026, and the owner-supplied `picture-perfect-recreation-31.zip`.

`Art.tsx` retains the reference SVG artwork. `reference.css` retains the live reference's compiled tokens and utilities, scoped to `.studio-lovable`. Preflight selectors use zero-specificity scoping; utility declarations override the host application's older Tailwind utilities only within this scope. Keyframes and font-family names are namespaced, and CSS property defaults are scoped instead of registering global properties. Reference font assets live under `public/assets/studio-reference/fonts`; the `Studio Reference` aliases prevent changes to other screens using Manrope. `integration.css` adapts existing LMS engines inside the reference presentation. No prototype router, backend, store, grading, or simulated progress is imported.

The persistent, account-keyed provider owns selected-week reads and scroll restoration. Activity selection is URL state. Existing historical Point/activity URLs resolve into the same workspace. The transient module menu also contains **More in Studio**, retaining operational pages and account actions absent from the reference.

Data remains canonical:

- Selected week: `studioHomeRead` / `useWeeklyLearning`.
- Authored grouping and resource roles: `useWebPointPlan` / `partitionHomeResources`.
- Poster: `assignedWeeklyPoster` / `posterPreview`, without completion writes.
- Media, reading, notebook, preferences, reflection: existing Studio rooms and lifecycle.
- Quiz: `QuizActivity` with the component-scoped requirements loader. Scores and completion come from server responses.

Optional unavailable content is omitted or reported. No title-based resource classification, guessed Point numbering, invented reflection requirements, mock learner state, or fabricated completion is permitted. The real reflection form retains its required evidence/KSB/time sections even though the prototype has a simpler text-only form.

Verification artifacts, reference captures, the CSS conversion script, and the detailed acceptance report are local under `.local/studio-lovable-integration/`. They are not deployment assets.
