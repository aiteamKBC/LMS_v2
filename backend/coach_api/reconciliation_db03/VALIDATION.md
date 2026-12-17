# DB-03C validation — 13 December 2026

Status: **package prepared; activation and full feature acceptance BLOCKED**.

## Completed checks

| Check | Outcome |
| --- | --- |
| Package tests | 18 pass: candidate graph/state, history collision rejection, original-file hashes, zero database operations, model-patch parity, exact physical learner ID types, signature semantics, optional unmanaged notification mappings, definition drift detection and execution guard. |
| Original graph | All 22 pending files still discoverable, unchanged; candidate is not discovered. |
| Candidate graph | No conflicts; exact target state reached; 90 state operations and zero database operations. No replaces declaration or fake-history mechanism. |
| Current Dev history | 352 records; all 22 candidate predecessor names unrecorded. 24 older recorded Coach names have no matching file in this checkout and require historical release compatibility evidence. |
| Existing schema | Captured 393 Coach/canonical-calendar columns plus definitions of related functions, triggers, indexes and 118 validated Coach constraints. No learner records in schema artifact. |
| Read-only query benchmark | Six existing-index plans; eight components, 46 owners per run. No demonstrated new-index benefit; no index created. |
| Overall OTJ preservation | 122 tests pass using the existing DB/network-denied runner. |
| Shared Studio Points preservation | 45 tests pass using the existing DB/network-denied runner. |
| Original migration source | Hashes checked; no migration source changed. |

Commands from repository root:

```powershell
backend/.venv/Scripts/python.exe -B backend/scripts/validate_coach_reconciliation_no_io.py --prepare
backend/.venv/Scripts/python.exe -B backend/scripts/validate_coach_reconciliation_no_io.py
backend/.venv/Scripts/python.exe -B backend/scripts/validate_overall_otjh_no_db.py
backend/.venv/Scripts/python.exe -B backend/scripts/validate_shared_points_no_db.py
```

## Coach feature comparison

The same 25 modules were run with unchanged models and with the proposal imported
in memory. Each run executed **296 tests**, reporting **83 failures and 42 errors**,
with no skips. The failing test identifiers and final error messages matched
between runs. Subtests/teardown errors can produce multiple reports for one test;
do not infer a passing-test count by subtracting these totals.

These are not green feature runs. Several tests attempt real fixture/query work
which the runner explicitly forbids; Windows async transport tests also encounter
the network-denial guard. Remaining failures include existing mock/fixture drift,
missing `activity_plan_snapshots.start_worker` expectations, an email-redaction
expectation, and `signature_scope_sql` missing in the source-extraction fixture
used by the monthly-signature test. No unrelated production code or tests were
changed to hide or fix these failures.

| Area | Evidence / limitation |
| --- | --- |
| Dashboard, caseload and activity plan | Included section, hidden-learner, completion-date, activity-plan, OTJ-cache and caseload suites. No failure reports in these modules in the final comparison. |
| Attendance | Profile/last-four tests included; selected attendance and Case File paths still hit forbidden DB operations or fixture identity mismatches. Full acceptance blocked. |
| Reviews and historical claims | Completion and historical-claim/ownership suites included; review-list reader has an unmocked DB path. No new claim writer introduced. |
| Calendar | Reschedule suite included; holiday-calendar fixture cannot provide its required data under the guard. Real booking races not exercised. |
| Recording Jobs | Worker scheduling/error suites included; existing fixture expectations fail. Durable lease/claim integration tests create tables and were not run under zero-table scope. |
| OTJ / KSB | Projection and monthly-signature suites included, with DB/source-extraction blockers. Shared Overall OTJ regression suite passes separately. |
| Evidence / recording media | Evidence API, saved evidence, transport, failure and quality suites included. Saved-data and transport tests encounter denied I/O; live files and providers untouched. |
| Signatures | Completion tests and package SET NULL/snapshot-state assertions included. Real account deletion, FK behavior and concurrent signing require isolated PostgreSQL fixtures and remain blocked. |
| Authorization / CSRF | Integration suites were attempted under denial guards and require DB fixtures. They did not write; this is not an authorization acceptance pass. |

Exact module list and full traces are retained in `baseline_tests.json` and
`proposed_tests.json`. Reproduce without altering the list:

```powershell
$coachSuites = (Get-Content -Raw backend/coach_api/reconciliation_db03/baseline_tests.json | ConvertFrom-Json).suites
backend/.venv/Scripts/python.exe -B backend/scripts/validate_coach_reconciliation_no_io.py --report backend/coach_api/reconciliation_db03/baseline_tests.json @coachSuites
backend/.venv/Scripts/python.exe -B backend/scripts/validate_coach_reconciliation_no_io.py --proposed-models --report backend/coach_api/reconciliation_db03/proposed_tests.json @coachSuites
```

The repository-root `.venv` lacks Django and the system interpreter lacks
botocore. Preliminary runs with those interpreters were superseded by the
prepared `backend/.venv` runs above; no packages were installed or upgraded.

## Unresolved gates

- Supported deployment bindings/history and the 24 historical Coach source files.
- Full PostgreSQL tests for deletion, uniqueness, locking, jobs and authorization;
  requires a separately approved disposable-fixture scope. No tables were created.
- Representative index A/B benchmark; this package does not approve creation.
- Separate pending-catch-up constraint execution review and lock-window validation.
- A fresh consistent target schema snapshot before any eventual activation.

Teams baseline: NOT REQUIRED — no Teams source or shared runtime API changed.
Expanded Teams checks: NOT REQUIRED for this inactive package. Calendar/recording
tests above are feature evidence, not proof of live Teams availability.
Live Teams: NOT RUN. Frontend code and active model code: unchanged.
No live database writes, migration execution, backups, account deletion, learner
changes, Production access, publishing or deployment occurred.
