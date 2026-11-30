# Feedback Quality tickets

## Behavior

New completed feedback queues a durable job in the submission transaction.
After commit, Negative (<50%) and Neutral (50% to <75%) responses create one
Quality Team ticket using the existing deterministic response UUID. Positive,
unscored and draft responses do not create tickets. Existing feedback is not
scanned or backfilled by this worker. Existing explicit escalation endpoints
retain their behavior.

Identified learners use the existing support-ticket record and portal adapter.
Guests, learners without a login account, and anonymous forms use the feedback
job's general ticket record. Anonymous portal tickets omit respondent identity,
email and delivery/meeting titles. They have no learner account or conversation.
General creation refuses an incompatible portal schema rather than inventing
an account. Transient failures remain visible as Pending synchronization.

Feedbacks reads portal status on refresh/focus and every 30 seconds while visible.
Its detail panel refreshes while idle, preserving unsaved drafts. Explicit status
changes commit remotely first, then locally; a durable remote marker permits
retry after a partial failure. The worker also merges portal Closed states into
local tickets captured by the new durable response links, without clearing notes,
assignment or replies. Other Quality Team tickets are not scanned or changed.
It never reopens a
ticket during creation retries. Internal notes and assignment remain staff-only
LMS management fields; native portal assignees/notes are not synchronized.

Assigned cells also open an inline staff selector in the Feedbacks table. Staff
can save a new assignee or clear the assignment without opening View. The editor
loads the existing authorized detail endpoint and submits only an `assign`
action with its current server version. Failed saves retain the selection and
request ID; refreshing options retains the draft while loading a fresh version.
Rows without a linked ticket or with pending synchronization cannot be assigned.

Before the automation migration is installed, existing ticket reads and
management remain available. The collection reports `automationReady: false`
and Feedbacks shows a setup notice while retaining actual portal states and
ticket filters. The read-only readiness check is not cached and does not create
tables. Database connectivity/permission errors still return an error; they are
not treated as an empty ticket list. Submission capture and the worker still
require the migration so no durable jobs are silently dropped.

## Release prerequisites (not applied by development tests)

1. Verify the actual default/enrolment and `Database_ticket_system` targets and
   backup/restore points. On 29 November, read-only inspection confirmed both
   LMS support ownership fields and portal `tickets.learner_id` are NOT NULL;
   the new feedback job table was absent. No live schema/data changes were made.
2. Review the Ticketing application's list, count, detail and closure endpoints
   for general tickets: use optional/left learner joins, retain Quality staff
   access gates, display Guest/Anonymous labels, hide conversation/chat actions,
   and do not expose these records to learner accounts. This repository does
   not contain that application's source; its UI compatibility is unverified.
3. After the portal application supports general tickets, review/apply
   `backend/sql/2026-11-29_feedback_general_quality_tickets.sql` **only to the
   Ticketing database**. It keeps learner foreign keys and requires identity for
   other tickets, permitting NULL solely for the narrowly scoped LMS general
   Quality records. It does not create accounts or rewrite existing tickets.
4. Review migration `engagement_api/0016_feedback_quality_tickets` and apply it
   to the canonical LMS default DB before running submission automation or its
   worker. Existing ticket queries work before installation. It adds an unmanaged ORM model's backing table,
   FK and retry index. Follow the repository's reviewed merged-main release
   process; this document does not authorize deployment or database writes.
   For manual SQL-console installation of this table, the matching standalone
   script is `backend/sql/2026-11-29_feedback_quality_tickets.sql`. Run it only
   against the canonical LMS default database, not `Database_ticket_system`.
   Manual SQL does not mark the Django migration applied; the migration's
   idempotent installation can still be run later through the normal release.
5. Run a supervised worker (restart on failure), from backend:

   ```powershell
   python manage.py process_feedback_quality_tickets --watch --interval 30 --limit 100
   ```

   One pass omits `--watch`; `nextCursor` resumes a bounded closure scan via
   `--after-id`. Watch mode advances through batches and cycles automatically.
   Allow for a complete scan, not just 30 seconds, on large ticket stores.
   Count output contains no learner content. Monitor pending/failed jobs and
   worker health; immediate happy-path creation does not replace retries.
6. In an explicitly identified staging environment, validate learner, guest and
   anonymous Neutral/Negative submissions; Positive/unscored/draft exclusions;
   repeated submissions and provider failures; closure from each screen; and
   forbidden-role access. Verify the same public ticket appears in both UIs.
   Do not use production submissions, mail or Teams as regression fixtures.

Rollback preserves queued jobs and ticket history. Stop the worker and restore
the previous reviewed application build if needed. Do not drop the feedback job
table or delete general tickets. Restoring portal NOT NULL requires first
resolving every general record through a separately reviewed preservation plan;
never assign a fake learner or delete records just to restore that constraint.

## Isolated checks

From backend, `python -m engagement_api.run_quality_ticket_tests` uses an explicit
in-memory SQLite job table and mocked Ticketing transport, with external network
denied. It validates policy, persistence/retries, permissions, private notes and
closure merges, not PostgreSQL migration execution or the external portal UI.

For PostgreSQL integration, initialize a **new** local cluster below
`.local-runtime/feedback-quality-pg-*`, listening on 127.0.0.1 with the dedicated
`quality_test` role. Then from backend:

```powershell
python -m engagement_api.run_quality_ticket_postgres_tests --port 55439 --data-directory D:\project\LMS_v2\.local-runtime\feedback-quality-pg-20261129
```

The runner verifies the actual server/cluster directory, creates a uniquely named
disposable database, applies both migration SQL and portal constraint twice,
uses synthetic records and denies external network, then removes only its test
database. It tests actual PostgreSQL constraints, creation/retry and closure in
both directions. It does not initialize/start the cluster or touch the live DBs.
Live portal checks still require an explicitly identified staging environment
and the Ticketing application's source/UI compatibility review.

## Local validation, 29 November 2026

Before the inline assignment follow-up, the local implementation passed these checks. No commits, pushes,
deployment, live migrations, live tickets or outbound messages were performed.

| Working directory | Command | Result |
| --- | --- | --- |
| backend | `.\.venv\Scripts\python.exe -m engagement_api.run_quality_ticket_tests` | PASS, 48 tests |
| backend | `.\.venv\Scripts\python.exe -m engagement_api.run_quality_ticket_postgres_tests --port 55439 --data-directory D:\project\LMS_v2\.local-runtime\feedback-quality-pg-20261129` | PASS, 9 tests; includes actual missing-table rollout regression; migration and portal SQL reapplied idempotently |
| root | `npm.cmd --prefix frontend run test -- src/pages/dashboard/components/FeedbacksPage.test.tsx src/api/feedbackQualityTickets.test.ts src/api/employerFeedback.test.ts src/pages/employer/EmployerFeedbackPage.test.tsx --maxWorkers=2` | PASS, 34 tests across 4 files |
| root | `npm.cmd --prefix frontend run type-check` | PASS |
| root | `npm.cmd --prefix frontend run lint` | PASS |
| root | `npm.cmd --prefix frontend run build` | PASS; warnings in unchanged CSS/dependency code (`@apply`, lottie eval, large chunks) |
| root | `git diff --check` | PASS |

Teams baseline and expanded backend checks: NOT REQUIRED; no Teams file or
function/type/API consumed by a listed Teams file was changed. Live Teams:
NOT RUN. Visual browser validation and the external Ticketing portal UI:
NOT RUN. Live activation remains outstanding: portal compatibility review,
reviewed schema application and worker installation/startup.

### Inline assignment follow-up

Changed only the Feedbacks table, its new `FeedbackAssignmentCell` component,
local styles and frontend regression tests. Existing detail management uses the
same save callback with an explicit response ID. Backend contracts, database
schema and Teams behavior are unchanged by this follow-up. Tests use synthetic
records and mocked transport; no live assignments were made.

From root:

```powershell
npm.cmd --prefix frontend run test -- src/pages/dashboard/components/FeedbackAssignmentCell.test.tsx src/pages/dashboard/components/FeedbacksPage.test.tsx src/api/feedbackQualityTickets.test.ts --maxWorkers=2
```

PASS: 27 tests across 3 files, including direct row assignment without fetching
answers, unassignment, save retry identity, conflict refresh, keyboard cancellation
and concurrent-submit protection. `npm.cmd --prefix frontend run lint` and
`npm.cmd --prefix frontend run build`: PASS, with the same build warnings listed
above. Teams baseline and expanded backend checks: NOT REQUIRED. Live Teams and
live browser/assignment validation: NOT RUN.
`npm.cmd --prefix frontend run type-check` and `git diff --check`: PASS.
