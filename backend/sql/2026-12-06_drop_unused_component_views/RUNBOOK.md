# Drop unused curriculum component views

Drops `curriculum.component_ksb_weighting`, `curriculum.component_learning_summary` and
`curriculum.component_learning_lineage`. Target: **dev** (`lms-ideal-architecture`).

## Why they can go

- No application code reads them. The only references are old migrations
  (`curriculum_api` 0040-0042, `learner_api` 0007), `sql/2026-09-22_widen_curriculum_titles.sql`,
  `scripts/audit_canonical_ksb.py` (lists them as evidence only) and docs.
- No other view or function depends on them, apart from the two that sit on `component_learning_lineage`.
- `pg_stat_statements` on dev from 2026-11-08 to 2026-12-06 shows a single call, a manual
  `select ... limit` on `component_ksb_weighting` by `neondb_owner`.
- They are plain views: no data, indexes or triggers. KSB weights live in
  `curriculum.ksb_component_mappings.weight` and are untouched.
- Dropping them has no performance effect. It only removes the need to drop and recreate them when a
  column they read changes type.

## Run order

1. `01_preflight_readonly.sql`: read-only. Compare the results to the expectations at the top of the file; stop on any mismatch.
2. `02_apply.sql`: drops the three views in one transaction. No CASCADE, so an unexpected dependent makes it fail and change nothing.
3. `03_verify_readonly.sql`: expect `remaining_views = 0`.

`rollback/rollback.sql` is **not** part of the run order. Run it only to restore the views.

## Tested

On 2026-12-06 the drop (02) followed by the rollback was executed on dev inside one block that
raised at the end, so nothing was committed. After the rollback all three `md5(pg_get_viewdef)`
values matched the originals exactly. The views were confirmed still present afterwards.

## Not covered

Production (the original database) has 21 views in `curriculum`, including these three. Its
`pg_stat_statements` was reset on 2026-12-06, so there is not yet evidence that they are unused
there. Do not run this bundle on production without repeating the preflight after statistics
have accumulated.
