# LA-06B / LA-09C Monthly Actual reconciliation

This package is an owner-review artifact. Nothing in this directory is invoked
by application startup, migrations, or tests.

## Immutable history and forward repair

- `learner_api.0030_monthly_actual_summary_events` remains byte-for-byte
  historical. It must not be edited or executed against the canonical schema;
  it names the removed Event 9 and Event 15 relations.
- `learner_api.0041_la06b_model_state` reconciles unmanaged Django model state
  only and has no database operations.
- `learner_api.0042_canonical_monthly_actual_invalidation` is the forward
  physical repair. It validates all dependencies before changing any function
  or trigger, installs exactly 27 source events / 81 enabled statement triggers,
  removes only the obsolete owned Event 9 and Event 15 functions/triggers, and
  verifies a versioned catalog contract before the transaction can commit.
- The forward repair does not update KSB rows, monthly targets, signatures,
  finalization history, locks, cached values, or other business data.

## Recorder reconciliation sequence

1. Stop application writers and refresh workers for the maintenance window.
2. Run `04_batch_1_proven_prerequisites.sql` unchanged in the Neon Dev SQL
   Editor. Its strict catalog/recorder checks run inside one transaction and
   the default `ROLLBACK` must produce `REHEARSAL_ROLLED_BACK` with zero
   persisted batch rows.
3. After owner review, change only that script's final `ROLLBACK` to `COMMIT`
   and run the complete script again. It adopts exactly 13 individually proven
   migrations and changes only `public.django_migrations`.
4. Run `01_monthly_actual_preflight.sql` in `psql` against project
   `green-term-97168878`, branch `br-raspy-sky-abvs8lq9`. It is read-only,
   always rolls back, and must run before 0030 is recorded.
5. Run `05_batch_2_remaining_adoptions.sql` unchanged in the Neon Dev SQL
   Editor. A successful rehearsal reports 13 recorded candidates and
   `REHEARSAL_ROLLED_BACK`.
6. After owner review, change only Batch 2's final `ROLLBACK` to `COMMIT` and
   rerun it. It adopts 18 additional proven migrations, including guarded 0030,
   leaving only `learner_api.0042_canonical_monthly_actual_invalidation`
   unrecorded.
7. Without reopening application traffic, execute the targeted 0042 forward
   migration normally. Never recorder-adopt 0042: its RunPython operation must
   install and verify the canonical 27-source / 81-trigger contract.
8. Run `03_monthly_actual_postcheck.sql`, then the disposable PostgreSQL gate:

   ```powershell
   $env:LMS_TEST_PG_BIN='C:\Users\DELL\AppData\Local\Temp\lms-ksb-pg16\portable-tar\pgsql\bin'
   python backend/scripts/test_monthly_actual_invalidation_postgres.py
   ```

Recorder adoption must not be separated from the forward migration by an
application-serving interval. No script here authorizes a Neon write.

