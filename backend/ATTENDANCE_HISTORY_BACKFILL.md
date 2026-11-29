# Verified attendance history repair

The deployed readers need migration `learner_api.0028_attendance_mode_history`.
Installing it alone does not repair legacy Recorded preferences without mode
history. The approved rule for this repair is **verified dates only**. Never
substitute `attendance_preferences.updated_at`, today's date, a group name, the
first recording watched, or a planned start date for a verified conversion.

`backfill_attendance_mode_history` prepares and validates a private manifest. With
`--apply` it installs **only 0028** and its events in **one database transaction**.
If any validation, lock, migration, insert or verification fails, both the schema
installation and inserted events roll back. It does not modify preferences,
attendance evidence, recordings, meetings or invitations. Its default is a
read-only dry run; it will not infer a date or silently omit an uncovered Recorded
learner. An exact rerun inserts no duplicate events. Conflicting existing history
is rejected, never overwritten.

## Release prerequisites

- Run from reviewed code in the intended backend release environment. This local
  change is not installed in the deployed image automatically.
- Verify the database target and a usable backup/restore point. Both Django
  `default` and `enrolment` must identify the same database, as required by 0028.
  Applying requires **direct**, non-pooled PostgreSQL connections for both aliases.
  Do not change shared `.env` files to run a test.
- Migration 0027 must already be applied. The command rejects any plan containing
  other migrations, reversals, or inconsistent migration/schema records. Do not
  use `--fake` and do not apply 0028 separately for this combined repair.
- Keep the previous reviewed image/build available. Coordinate this repair with
  other releases and attendance preference updates; do not deploy concurrently.
- Keep the manifest and source evidence in access-controlled storage **outside
  this public repository**. It contains internal learner identifiers. Do not
  paste real manifests into issue comments or public pull requests.

## 1. Export the read-only template

From the backend directory, in the target environment, create a new private file:

```sh
python manage.py backfill_attendance_mode_history --template /secure/attendance-history.json
```

`/secure` here means an existing access-controlled directory selected by the
operator. Replace it with that directory's real absolute path. Existing files are
never overwritten. On POSIX the new file is created with mode 0600. The template
includes each current Recorded learner lacking history, their current preference
timestamp for change detection, and a fingerprint of the database target. It does
not change the database or print learner details. A template may be exported using
the matching Neon pooled endpoint; apply uses its direct endpoint.

## 2. Fill the complete verified histories

Preserve the template's target fingerprint, learner IDs, `expected_mode` and
`expected_updated_at`. Fill **all** `events` lists using verified records.
Example event for a **synthetic** learner whose Live-to-Recorded approval is
documented at that exact instant:

```json
{
  "previous_mode": "live",
  "mode": "lazy",
  "effective_at": "2026-11-01T10:00:00+00:00",
  "inferred": false,
  "evidence": "Approval reference EXAMPLE-123 with verified effective time"
}
```

Use an explicit UTC offset. Do not turn an approval *request* or an email's send
time into an effective approval. If the evidence gives only a date, the effective
time requires an explicit business decision; do not silently choose midnight.
Include every verified switch in chronological order, including returns to Live.
Adjacent events must join continuously and have distinct instants. The final
event must match the current preference. For confirmed Recorded **from the
beginning**, the first event must explicitly have `previous_mode: "lazy"` and
`mode: "lazy"`, with evidence that it was Recorded from the beginning. This initial
mode applies even to sessions before the event; it must not be used as a shortcut
for an unknown conversion date.

The command validates structure and database consistency; an operator must verify
the authenticity and completeness of the referenced evidence. `inferred: true`
is rejected. `expected_updated_at` detects stale snapshots; it is **never** used
as an event's effective date. A missing date blocks the repair. If updates occur
after export, regenerate the template and reconcile it with the evidence.

## 3. Preview and validate in isolation

```sh
python manage.py backfill_attendance_mode_history --manifest /secure/attendance-history.json
```

This checks coverage of all Recorded learners without history and prints only
aggregate counts and a SHA256 digest. It makes no database changes. Save the
reviewed manifest, its digest, the evidence references and the restore point in
the private release record.

Before production, test on a verified isolated PostgreSQL copy at 0027 with
representative, sanitized preferences. Generate a separate manifest for that
target: a production manifest deliberately cannot be used on a different target.
Verify: missing evidence aborts with 0028 still unapplied; complete evidence applies
0028 and all events; an exact rerun adds zero events; an insert failure rolls back
the migration record, schema and events; a concurrent preference update is blocked
or causes stale-manifest rejection. No production learners or external services
should be involved in this test.

## 4. Apply the combined repair and verify

After the evidence and isolated PostgreSQL checks pass, use the same reviewed
manifest and verified target:

```sh
python manage.py backfill_attendance_mode_history --manifest /secure/attendance-history.json --apply
python manage.py showmigrations learner_api --database default
```

The command revalidates everything under locks, creates the trigger, inserts only
missing verified histories, and verifies that preferences are unchanged before
committing. Reads can continue while preferences/history writes briefly wait;
lock acquisition times out after five seconds, and statements after thirty.
The existing 0028 migration is reused rather than copied or marked applied by hand.

After commit, confirm 0028 is checked and no current Recorded preference lacks
history, then reload the affected employer and learner attendance/dashboard
requests. They must return successful payloads and correct historical attendance,
not just empty fallback data. Check the matching application logs for errors.
The separate historical statement timeout needs its own diagnosis if it recurs.

## If verified dates are unavailable

Do not apply this repair or invent dates. The operational alternative is a reviewed
rollback to a release that does not depend on attendance history, using the existing
release/rollback procedure. Verify which image/build is actually last-good; do not
assume the immediately preceding commit removes every new reader. Keep the new
code available for a later release after evidence is complete. This document does
not execute or authorize a deployment/rollback by itself.

## Local validation limits

The isolated unit suites use dummy database backends and mocks. They validate date
rules, coverage, idempotent planning, stale state and migration scope; they cannot
establish PostgreSQL DDL, trigger, locking, or transaction behavior. The isolated
PostgreSQL checks above are required before production execution.
