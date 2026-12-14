# DB-03C canonical reconciliation package

Prepared 13 December 2026. **INACTIVE / BLOCKED for activation.**

The owner approved preparation, not live migration execution. This package does
not edit active models or retire any original migration. `canonical_state.py.txt`
is outside Django discovery and refuses both `apply()` and `unapply()` even if
accidentally loaded. Never use `--fake`, edit migration-history rows, or append
this proposal after the unsafe existing chain and assume that solves it.

## Review artifacts

- `models.py.patch`: proposed model alignment, not applied. Existing scalar
  relationships remain on canonical columns; signature account links use
  SET NULL; historical identity snapshots remain. Known duplicate metadata is
  removed. Existing PostgreSQL index names are preserved. The physical calendar
  learner column remains integer; reviewed other Coach learner columns are bigint.
- `canonical_state.py.txt`: one candidate containing 90 **state operations** and
  **zero database operations**. CreateModel/AddField/RemoveField/DeleteModel inside
  SeparateDatabaseAndState describe Django metadata only; they emit no table,
  column or data SQL. No intermediate completion-reminder models are introduced.
- `plan.py`: builds and checks the hypothetical graph without a DB connection.
  It refuses any history containing one of the 22 proposed predecessor names,
  unexpected external dependents, missing applied ancestors or graph conflicts.
- `source_hashes.json`: frozen hashes of every current Coach migration file.
  Regeneration refuses changes rather than silently accepting a new baseline.
- `dev_history.json`: 352 Dev migration records, rechecked on 13 December.
  This is one environment's evidence, not approval for another environment.
- `dev_schema.json`, `schema_contract.py`: definition-level catalog evidence and
  pure comparison for columns, functions, triggers, indexes and constraints.
  Comparisons detect definition changes, disabled triggers and invalid indexes;
  names alone are insufficient. No connection or write function is provided.
- `catchup_constraint.sql.txt`: separately reviewed, inactive constraint proposal.
- `chart_benchmark.json`: read-only EXPLAIN ANALYZE plans with existing indexes.
- `baseline_tests.json`, `proposed_tests.json`: full regression outcomes, including
  failures. The proposed models are imported only inside an isolated test process;
  the working `models.py` remains unchanged.

## Approved behavior boundaries

Keep existing Coach, Learner and Curriculum ownership, meeting reassignment,
recording-job leases, attendance evidence, review revisions and historical readers.
No replacement of ownership guard functions is proposed. New Actual Session
claim creation remains suspended; no claim checks/indexes are installed here.

Notification readers/writers remain unchanged. Their two optional model mappings
become unmanaged in the proposed model state so migrations cannot provision new
storage. Existing installations with those tables retain the same runtime paths.
Dev lacks the tables: email delivery is not made available by this package. The
existing best-effort path and its visible warning behavior are not replaced with
fabricated success. No eligibility cutoff is seeded or reset.

The existing signature account FK and equality CHECK are retained exactly.
The proposed ORM SET NULL mapping agrees with Dev; historical signer ID, name,
email, signature and timestamp remain independent of current login ownership.
Other deletion guards can still block account deletion. Nothing authorizes an
account deletion or a signature backfill.

## Reconciliation of the 22 pending migration files

All listed files remain unchanged and discoverable today. The following is the
candidate replacement plan, conditional on supported deployment-history proof.

| Original migration | Candidate treatment |
| --- | --- |
| 0027_attendance_profile_links | Retire redundant physical links; final state uses existing columns. |
| 0028_coaching_recording_job | Adopt existing storage in state; retain jobs and leases. |
| 0029_coaching_calendar_index | Adopt existing cache models/indexes in state. |
| 0030_coaching_completion_reminders | Retire obsolete create/drop chain. |
| 0031_merge_coaching_features | Consolidate graph-only merge. |
| 0032_aptem_actual_session_claim_integrity | Defer new claims and SQL; preserve historical readers. |
| 0033_aptem_imported_meeting_ownership | Adopt existing canonical registry and preserve current guards. |
| 0034_merge_attendance_profile_links | Consolidate graph-only merge. |
| 0034_review_attendance_link | Adopt existing evidence/revocation storage in state. |
| 0035_review_attendance_expected_person | Adopt existing target fields and active uniqueness. |
| 0036_merge_attendance_profile_and_expected_person | Consolidate graph-only merge. |
| 0037_allow_pending_absence_catchup | Keep isolated SQL proposal; never included in state adoption. |
| 0038_review_booking_reschedule | Adopt existing historical booking model in state. |
| 0039_review_reschedule_evidence | Adopt existing evidence_manifest field in state. |
| 0040_rename_learner_identity_fields | Include final canonical identities in state. |
| 0040_unmatched_attendance_notice | Defer provisioning; retain unmanaged optional mappings and runtime. |
| 0041_calendar_canonical_owner | Map canonical Learner calendar in state, no physical move. |
| 0042_activity_plan_database_events | Verify existing matching definitions; no reinstall. |
| 0043_merge_unmatched_attendance | Consolidate graph-only merge. |
| 0044_coach_absence_canonical_owner | State alignment, no conversion/FK rebuild/duplicate indexes. |
| 0045_normalize_remaining_coach_state | Final state only; omit backfills, drops, guard strengthening and RESTRICT change. |
| 0046_owner_coach_model_state | Final state only; omit duplicate expression uniqueness. |

Candidate parents: Coach 0027_coaching_quality_suggestion and
0028_legacy_template_hours_defaults; learner 0042_canonical_monthly_actual_invalidation;
login 0003_announcement; read_models 0002_optimize_outbox_claim_index. Transitive
dependencies remain. Login 0003 is unmanaged model state, not table creation.

## Exact proposed database changes

1. **Canonical state adoption: no schema or application-data SQL.** In any future
   approved activation Django would record the new reconciliation migration in
   its normal history; it would not claim the retired names had executed.
2. **Catch-up: only replace Coach.coach_absence_report's
   coach_absence_recovery_valid CHECK**, allowing a NULL catch-up key while a
   booking is pending. Preserve recorded/alternative rules. No row corrections.
   The SQL remains separately reviewed and must not run now.
3. **No other Coach SQL:** no new tables/columns, DROP TABLE, identity backfills,
   FK rebuilding, signature policy changes, ownership-function changes or duplicate
   constraints/indexes. Do not drop existing indexes as part of this package.
4. **Chart work remains suspended:** no new covering indexes or replacement of
   Coach.coach_chart_event_16 is currently approved by this package. Preserve
   learner 0047's recovery-boundary design and independent performance proposal.
   Learner 0044-0047 and curriculum 0104 remain suspended.

## Definition verification

Coach 0042's 24 function bodies matched after whitespace normalization, including
pg_catalog search paths; all 67 trigger definitions matched and were enabled.
The two dependency indexes matched their expressions/predicates. The stored
contract now compares exact captured definitions, without altering SQL literals.
All 118 inspected non-NOT-NULL Coach constraints were validated. Absence/manual
indexes have matching key order under canonical names; imported review uniqueness
already covers (coach_id,event_key). The signature CHECK already matches, and its
FK is SET NULL. The old pending-catch-up CHECK remains the only selected Coach
constraint delta. Current ownership functions deliberately remain unchanged.

## Benchmark and index decision

Six read-only SELECT plans alternated OR and UNION owner lookup over the same
eight ordered components, producing 46 distinct owners in every sample.

| Variant | Execution times, ms |
| --- | --- |
| Existing OR | 5.291 first sample; 1.560; 1.556 |
| Proposed UNION, existing indexes | 1.791; 1.870; 1.736 |

This small sample does not establish a gain, trigger lock duration, or the benefit
of new covering indexes. It is not a representative disposable-database benchmark.
Existing component/module indexes can support lookups but lack the proposed
INCLUDE columns; one of the three proposed covering indexes already exists.
Do not approve new indexes from these results. A representative isolated A/B test
with/without the two missing covering indexes, multiple changed-row batch sizes,
write overhead, buffer/heap-fetch counts and trigger lock duration remains blocked
by the no-new-index/no-database-write scope.

## Activation gates

1. Establish actual Hostinger/AWS/staging/worker database bindings and deployed
   release revisions through separately permitted evidence. Production was not
   accessed. Retain recovery compatibility for archived releases.
2. Verify all 22 exact names are unapplied in every supported target. If any has
   been applied, stop: this candidate is not that environment's transition design.
3. Reconcile recorded historical names absent from the current source checkout;
   preserve original release artifacts and every applied history entry.
4. Recollect complete schema catalogs under a consistent read-only snapshot;
   run the strict definition contract against the intended target. The supplied
   Dev evidence was collected with read-only queries, not one coordinated snapshot.
5. Resolve regression blockers and run isolated PostgreSQL transaction, deletion,
   notification, recording lease and authorization integration tests under a
   separately approved disposable-test scope. Do not create test tables now.
6. Only then review the explicit file retirement/dependency patch, model patch,
   verified preflight integration and removal of the candidate's execution guard.
   Fresh/legacy databases lacking canonical storage are unsupported by this
   zero-DDL adoption; they require a separate transition, never silent provisioning.

## Reproducible safe commands

From the repository root, use the prepared backend environment (no install):

```powershell
backend/.venv/Scripts/python.exe -B backend/scripts/validate_coach_reconciliation_no_io.py --prepare
backend/.venv/Scripts/python.exe -B backend/scripts/validate_coach_reconciliation_no_io.py
```

`--prepare` regenerates local review artifacts only. It never applies the model
patch or discovers/applies the candidate as a migration. The runner denies Django,
SQLite, direct psycopg and network connections and disables application startup
workers. Feature test names and exact results are recorded in the two JSON
reports; add `--proposed-models` to test the patch in memory. Database-dependent
tests must remain blocked rather than weakening these guards.

See VALIDATION.md for final results and limitations. No frontend/Teams files were
edited, no live workflows ran, and no commits, publication or deployment occurred.
