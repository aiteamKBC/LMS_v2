# FC-04 blocked KSB-dependent cleanup

This is deliberately **not executable SQL**. The safe FC-04 script excludes
these operations because the business decision to isolate Free Course KSB
eligibility has not been approved.

## Exact blocked scope

- 174 Free Course `learner_progress_entries` across 25 canonical learners.
- 754 `ksb_learner_progress` mappings.
- 609 mappings are currently verified and not excluded.
- 95 mappings currently count as achieved evidence.
- 18 distinct KSB codes are represented.
- 29 reporting segments, 196 revisions, 348 activity-source rows and 174
  journal rows remain attached to this scope.
- 28 learner/month scopes are affected; three have confirmed historical
  signatures and five have a historical finalized event. Their persisted
  snapshots, signatures and digests must remain unchanged.

## Approval required

Choose one policy before generating the final zero-row deletion script:

1. **Archive-only KSB history:** approve removal of all 754 mappings from live
   programme KSB eligibility while retaining the FC-04 backups permanently.
2. **Preserved live eligibility:** approve a canonical KSB-evidence relation
   that can reference dedicated Free Course progress without retaining a main
   programme ledger row. This requires DB-team schema and reader decisions.

The backend changes requiring the same decision are:

- `learner_api/canonical_learning.py::metrics_from_records`
- `learner_api/ksb_domain.py::point_counts_sql`
- `learner_api/student_activity_data.py::read_evidenced_ksb_counts_bulk`
- Coach KSB projections consuming `canonical_learning.read_ksb_point_counts`

## Operations after policy approval

1. Revalidate the 174 rows and 754 mappings against
   `refactor_backup.fc02_lpe_before` and
   `refactor_backup.fc04_ksb_before`.
2. Implement and verify the approved KSB eligibility behavior.
3. Preserve or explicitly retire the 754 live mappings according to that
   policy; never rely on `ON DELETE CASCADE` implicitly.
4. Back up and reconcile the remaining segments, revisions, sources and
   journal links explicitly.
5. Delete only the 174 remaining Free Course ledger rows.
6. Invalidate and refresh only eligible open Monthly Actual caches through the
   FC-03 canonical main-only application reader.
7. Verify zero Free Course ledger rows, 9,188 dedicated progress rows,
   56.57 Free Course Actual, 267.92 Free Course Planned, and unchanged protected
   snapshots, signatures, finalizations, certificates and attempt digests.

Until that approval is recorded, the final zero-row state is blocked.
