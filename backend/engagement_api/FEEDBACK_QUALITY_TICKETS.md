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

Feedbacks reads portal status on refresh/focus and every 30 seconds while the
list is visible. Opening details pauses the list's polling. Its detail panel
refreshes while idle, preserving unsaved drafts. Explicit status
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
5. The ASGI/WSGI application automatically starts one Feedback worker thread per
   serving process on its first `/engagement_api/feedback/` HTTP request. New
   completion jobs wake it after commit. When worker signals are enabled and
   connected, the idle recovery check runs at most four hours apart. Due
   retries, closure scans and portal notifications can wake it sooner. The
   existing shorter polling applies when worker signals are unavailable.
   It never scans historical responses to create tickets. Health checks,
   WebSockets, unrelated routes, management commands and isolated test
   settings do not start it.

   A separately supervised worker remains optional, from backend:

   ```powershell
   python manage.py process_feedback_quality_tickets --watch --interval 30 --limit 100
   ```

   One pass omits `--watch`; `nextCursor` resumes a bounded closure scan via
   `--after-id`. Watch mode advances through batches and cycles automatically.
   Allow for a complete scan, not just 30 seconds, on large ticket stores.
   Count output contains no learner content. Monitor pending/failed jobs and
   worker health. `FEEDBACK_QUALITY_TICKET_WORKER=false` explicitly disables the
   in-process worker when operators choose standalone-only supervision. Database
   locks and deterministic IDs allow both worker forms to coexist safely.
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

### Positive responses shown as pending, 1 December 2026

Commit `8ca34efdd` moved creation entirely into the supervised worker. Completion
still queues every score band, but the collection/detail reads interpreted every
pending or failed job as a pending ticket before the worker had classified it.
An unprocessed Positive response could therefore display `Pending synchronization`
even though ticket creation correctly excludes Positive responses.

Both reads now apply the existing authoritative classification rule to unlinked
jobs: only Neutral/Negative responses show pending creation. Positive/unscored
responses have no ticket summary. Existing stored tickets, including those whose
response later becomes Positive, retain their real status and retry visibility.
Reads do not create tickets, consume jobs, rewrite scores or backfill responses.
At the time of this display fix, a separately supervised worker was required to
process eligible new submissions and mark ineligible jobs `not_required`. The
automatic runtime integration described below removes that manual prerequisite.

Validation: `python -m engagement_api.run_quality_ticket_tests` from backend
passed 75 isolated tests (in-memory SQLite, external transport mocked/blocked).
Frontend `feedbackQualityTickets`, `FeedbacksPage` and `FeedbackAssignmentCell`
suites passed 29 tests. Teams checks are NOT REQUIRED; no Teams file or consumed
contract changed. Live Teams, deployment and production writes were NOT RUN.

### Closure across Feedbacks, LMS support and the Ticketing system

The LMS support queue previously saved `closed` only in its local support row.
For an existing Quality ticket whose deterministic UUID matches a completed
feedback response owned by that row's learner, explicit support closure now
closes the existing portal copy first, then saves the local closure. Other
support tickets retain their existing behavior. Staff authorization, optimistic
status checks, notes, assignment, replies and ticket identity are preserved.
Explicit closure supports portal Open/Pending; email follow-ups remain Open-only.
A missing/failed remote copy returns an error rather than local success. If the
remote commit succeeds and the local transaction fails, the existing closure
worker reconciles it idempotently. No missing ticket is created by closure.

Feedbacks already closes both stores. Portal closure is displayed from the real
portal state and persisted locally by the worker. The explicit Reconcile action
now also persists a direct portal closure without requiring an LMS retry marker.
Learner support, the staff queue and the coach's LMS ticket view read the same
local support record; a page must refresh/refetch to display updated data.
Feedbacks polls visible pages every 30 seconds. This closure fix did not inspect
or start a live server reconciler. The subsequent runtime integration below
starts bounded reconciliation automatically within serving processes.

Validation from the repository root:

```powershell
Push-Location backend
.\.venv\Scripts\python.exe -m engagement_api.run_quality_ticket_tests
.\.venv\Scripts\python.exe -m engagement_api.run_quality_ticket_postgres_tests --port 55439 --data-directory D:\project\LMS_v2\.local-runtime\feedback-quality-pg-20261129
Pop-Location
npm.cmd --prefix frontend run test -- src/api/feedbackQualityTickets.test.ts src/pages/dashboard/components/FeedbacksPage.test.tsx src/pages/dashboard/components/FeedbackAssignmentCell.test.tsx src/features/feedback/FeedbackDashboard.test.tsx --maxWorkers=2
```

Results: 83 isolated unit tests, 11 PostgreSQL integration tests and 31 frontend
tests passed. PostgreSQL ran only against a verified disposable local cluster;
the runner created and removed its own uniquely named synthetic test database,
blocked external connections and exercised both closure directions, preservation
of other tickets/notes/replies, and recovery after a remote-commit/local-rollback.
The first expanded integration run exposed a missing `created_at` column in the
minimal test fixture; the fixture now includes the real support schema's ordering
column and all integration checks passed on rerun. No production schema/data was
changed. Teams baseline and expanded checks: NOT REQUIRED (no listed file or
consumed contract changed). Live Teams/browser verification and deployment:
NOT RUN. Existing Positive pending-display work remains in the same local diff.

### Automatic Neutral/Negative creation, 1 December 2026

The previous queue-only completion signal required operators to run the
standalone management command. Without that worker, Neutral stayed pending
despite being eligible. `quality_ticket_runtime.py` now integrates automatic
processing into both ASGI and WSGI, following the existing LMS runtime-wrapper
pattern. Signal callbacks wake it only after the source transaction commits;
rollback never starts ticket creation. HTTP requests only start/wake the worker,
and remote creation runs in its separate thread, retaining durable retry/backoff.
Already queued submissions are recovered after the first Feedback request.

The thread starts lazily once per serving process, restarts on a later request
if no longer alive, closes its own database connections after each bounded pass,
and survives transient errors. Tests, migrations and other management commands
do not start it. Multiple processes retain the existing database row locks and
deterministic UUIDs to prevent duplicate creation/reopening. Portal closure-page
failures do not discard their cursors or block other closure pages.

Final validation used the same commands above: 95 isolated unit tests, 12 local
PostgreSQL integration tests and 31 frontend tests passed. New tests cover commit
versus rollback, automatic Neutral/Negative creation, Positive exclusion, retries
without staff Sync, lazy ASGI/WSGI startup, command/test exclusions, thread reuse,
and recovery after transient failures. The PostgreSQL integration verifies that
a new Neutral submission creates its actual synthetic portal ticket after
commit and the Feedbacks summary reads Open. No live ticket was created as a
test; no schema migration or production deployment was performed. Teams checks
remain NOT REQUIRED: the wrapper forwards existing requests unchanged and does
not change any Teams-listed file or consumed request/response contract.

### Inline Feedback ticket status

The Quality ticket status in Feedbacks is now a clickable pill. Its anchored
popover offers Open, Pending and Closed, loads a fresh server version before
saving, and uses the existing authorized update endpoint with idempotent request
IDs. A successful save refreshes the row, status counts and other Feedback views
without loading the response answers or opening View. Creation/sync-pending and
unavailable tickets cannot be edited. Failure keeps the error and retry action
visible; repeated clicks cannot start duplicate concurrent writes. The panel is
portalled outside table overflow, supports Escape/focus return, and stays inside
desktop/mobile viewports.

The Feedback backend and its View panel now accept Pending as well as Open and
Closed. The portal/local status cycle preserves staff notes and assignment and
clears portal `closed_at` when reopening as Open/Pending. Shared support read
types, status filters and learner active counts recognize Pending. The support
queue can display its current Pending value without adding new status-write
options for ordinary support tickets. Quality audit View retains Open/Closed.

Validation: 97 isolated backend tests and 13 disposable local PostgreSQL tests
passed using the backend commands above. Frontend command:

```powershell
npm.cmd --prefix frontend run test -- src/pages/dashboard/components/FeedbackStatusCell.test.tsx src/pages/dashboard/components/FeedbacksPage.test.tsx src/pages/dashboard/components/FeedbackAssignmentCell.test.tsx src/api/feedbackQualityTickets.test.ts src/features/feedback/FeedbackDashboard.test.tsx --maxWorkers=2
npm.cmd --prefix frontend run type-check -- --incremental --tsBuildInfoFile node_modules/.cache/feedbacks-typecheck.tsbuildinfo
npm.cmd --prefix frontend run lint -- --cache --cache-location node_modules/.cache/feedbacks-eslint.cache
```

The five frontend suites passed 39 tests; final-state TypeScript and lint checks
also passed. A standalone Vite/Chrome preview with
synthetic API doubles verified the real component at 1280px and 360px widths,
including popover viewport bounds, escape from table clipping and Pending saves;
it did not contact Django, production databases or third-party APIs. Visual
artifacts remain ignored under `.local-runtime/feedback-status-*.png`. No live
ticket status was changed for validation. Teams checks: NOT REQUIRED; no listed
file or Teams-consumed contract changed. No commit, publishing or deployment.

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

## Deployment incident and guard, 30 November 2026

The deployed Feedbacks page reported 404 for the ticket collection endpoint.
Read-only GitHub deployment records established an out-of-order release:

- [Run 46391331731](https://github.com/aiteamKBC/LMS_v2/actions/runs/46391331731)
  deployed Feedbacks commit `9f9ed33f3`; API rollout started at 11:39 Cairo.
- [Run 46388624087](https://github.com/aiteamKBC/LMS_v2/actions/runs/46388624087)
  subsequently deployed older commit `c5f5000bf`; API rollout started at 11:54
  Cairo, and its frontend was uploaded afterwards. That older source does not
  register the `feedback/quality-tickets/` routes.

An unauthenticated 401 does not verify that a route exists: the global
`login.api_gate.ApiSessionGateMiddleware` rejects requests before URL resolution,
including requests to nonexistent routes. Do not use this response alone as a
ticket-route smoke check.

The local CI fix adds `.github/ci/deployment_freshness.py` inside the existing
deployment concurrency lock, before credentials, candidate upload, schema work,
promotion or frontend upload. It refreshes remote main without switching the
candidate checkout, verifies main ancestry, and requires an automatic candidate
to equal the fresh main tip. Default manual runs receive the same protection.
An explicitly supplied manual `ref` retains the existing intentional rollback
path, still restricted to commits merged into main. No extra token permissions
are introduced.

A stale run fails rather than succeeding with skipped publication, so it cannot
become a false changed-files baseline. Existing tests, security/schema gates,
parallel checks, one-at-a-time deployments and failure rollback remain in place.
If main advances after a candidate's CI begins, that candidate is blocked and
the newer run must pass its own checks; operators can explicitly select an older
reviewed ref for an intentional recovery. The successful guard writes only
candidate/main SHAs and its mode to `.deploy-state/freshness.json`.

Offline validation from the repository root:

```powershell
.\backend\.venv\Scripts\python.exe -m unittest discover -s .github/ci -p test_deployment_freshness.py -v
$taskGitBin = 'D:\Git\bin'
$env:PATH = $taskGitBin + ';' + $env:PATH
.\backend\.venv\Scripts\python.exe -m unittest discover -s .github/ci -p 'test_calendar_*.py' -v
.\backend\.venv\Scripts\python.exe -m unittest discover -s .github/ci -p test_tutor_video_release.py -v
```

Results: PASS (17 freshness tests, 55 existing deployment/schema/change-detection
tests, 5 Tutors release tests). The first shell-suite attempt selected Windows
WSL Bash, which is not configured, and failed; selecting the installed Git Bash
in the command environment resolved that prerequisite without changing tests.
Both changed workflow files also parsed with the existing `js-yaml` dependency;
`bash -n .github/ci/deploy.sh` and `git diff --check` passed.

Teams baseline/expanded checks: NOT REQUIRED (no listed Teams file or consumed
function/type/API changed). Live Teams: NOT RUN. No application, database,
running deployment, commit, push, PR or published site was changed by this fix.
The fix is local and still needs review, merge and an explicitly authorized
release. Recovery should publish the latest reviewed main backend and frontend
together; a backend-only rollout does not republish a frontend replaced by an
older deployment. Existing historical feedback is not backfilled by this guard.
Runs already created from the old workflow do not gain this guard retroactively.
Before the first protected recovery release, let those old deployment jobs finish
or have an authorized operator explicitly cancel them. Then publish the latest
reviewed main for both application parts and verify the ticket endpoint inside
an authenticated Quality staff session. The local fix did not perform those
release or authenticated live-verification steps.
