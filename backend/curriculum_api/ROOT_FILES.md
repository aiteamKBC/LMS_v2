# Why these files are still in the curriculum_api root

New code goes in a context package:
`catalogue/`, `meetings/`, `attendance/`, `reporting/`, `directory/`, `review_management/`,
each split into `api/`, `application/`, `domain/`, `infrastructure/`, `tests/`.

Nothing new belongs in this root. Every file still here is in one of the groups below, with what
keeps it here and what would let it move. When a file moves or a blocker is lifted, update this list.

Last checked: 2026-12-18. `config/test_architecture_boundaries_no_db.py` fails when a root file
is not named here.

## 1. Django app files

`__init__.py`, `admin.py`, `apps.py`, `models.py`, `urls.py`, `middleware.py`.

These stay. Django looks for them at the app root.

`_moved_modules.py` is installed by `__init__.py`; see section 2.

## 2. Old module names

### The table: `_moved_modules.py` (77 names)

Most old root modules have no file any more. `MOVED` in `_moved_modules.py` maps each old name to
its new module, and `__init__.py` installs an import hook, so `import curriculum_api.<old>`,
`from curriculum_api.<old> import x` and `patch("curriculum_api.<old>.x")` all return the new module
itself. Old and new names are the same object, so a `patch` on either name reaches both.

Code inside `curriculum_api` already imports the new path. The old names remain only because other
apps (coach_api, learner_api, engagement_api, mcp_api, content_export, scripts, login) or parity
fixtures still use them. Go to definition in an IDE does not follow an old name; use the new path.

**To retire an old name:**

1. Find every remaining user of the old name:
   `git grep -n "curriculum_api\.<name>\b\|curriculum_api import .*\b<name>\b\|<name>\.py" -- backend .github`
2. Also search `backend/curriculum_api/**/fixtures/*.json` and
   `backend/learner_api/**/fixtures/*.json` for `from .<name>` and `<name>.py:`.
3. Ignore `backend/phase1f_tests/image/*_baseline.json`: those are stale release inventories.
4. Delete its line from `MOVED` only when nothing is left.

Never add a name to `MOVED` while a file with that name is still in the root: the file wins only
until the hook is installed, which makes the result depend on import order.

### Shims that stay files (10)

These forward to the new path like the table does, but something needs the file itself:

| File | Why it stays a file |
| --- | --- |
| `authoring_read_transport.py` | Parity `test_transport_standalone` and `test_workspace_composition_standalone` read and check this file's source. |
| `calendar_read_rows.py` | Parity `test_calendar_composition_standalone` reads it by path. |
| `cache_scope.py` | Parity `test_runtime_ownership_standalone` reads it by path. |
| `module_live.py` | `test_runtime_ownership_no_db` and its standalone twin read it by path. |
| `catalogue_summary_reads.py` | `test_authoring_read_boundary_no_db` keys its fixture by `owner.__name__`; an alias would report `grouped_content`. |
| `session_attachments.py` | `.github/workflows/session-attachment-checks.yml` runs its job only `if [ -f backend/curriculum_api/session_attachments.py ]`. |
| `authoring_row_cache.py` | Has its own code, not only forwards. |
| `calendar_policy.py` | Has its own code (a facade over `catalogue.domain.calendar_policy`). |
| `delivery_dashboard.py` | Combines several new modules. |
| `programme_workspace_reads.py` | Combines several new modules. |

The first six can join the table once their reader reads the new path instead.

## 3. Teams files

Owned by the Teams workstream and covered by AGENTS.md section 5. Do not move them as part of a
layering change.

- `views.py`, `tests.py`
- `teams_*.py` (36 files)
- `live_session_delivery.py` and `test_live_session_delivery_no_db.py`.
  `.github/workflows/teams-checks.yml` runs that test by its root module name.
- `test_withdrawn_sessions.py`. It builds on `tests.CurriculumTeamsRequestTestCase`.
- `run_local_teams_tests.py`. `.github/workflows/employer-checks.yml` runs it by this path.
- Tests that `run_local_teams_tests.py` runs by name:
  - `test_attendance_run_assignment.py`
  - `test_session_artifact_recovery.py`
  - `test_teams_additional_people_postgres.py`
  - `test_recording_retry_postgres.py`. It also reads `session_results.py` by path.

**Unblocked by:** an explicit Teams task, with the Teams baseline and the expanded checks.

## 4. Video worker sources

`.github/ci/video_worker_incidents.py` (`SOURCE_FILES`) and `recording_health.SOURCE_FILES` hash
these files by path, and the two lists must match exactly. `.github/ci/video_worker_policy.py`
also limits the auto-repair agent to these paths.

- `bunny_stream.py`, `video_imports.py`
- `recording_backoff.py`, `recording_channel_source.py`, `recording_direct_fetch.py`,
  `recording_health.py`, `recording_identities.py`, `recording_retry.py`
- `session_archive.py`, `session_bunny.py`, `session_captions.py`
- `tutor_video_cache.py`, `tutor_video_evidence.py`, `tutor_video_gallery.py`, `tutor_video_jobs.py`,
  `tutor_video_names.py`, `tutor_video_pipeline.py`, `tutor_video_policy.py`,
  `tutor_video_runtime.py`, `tutor_video_speaker.py`, `tutor_video_staff.py`, `tutor_video_vision.py`,
  `tutor_video_layouts.py`
- Tests:
  - `test_tutor_video_layouts.py`. `meetings/tests/run_video_import_tests.py` runs it by its root
    module name, next to the video worker suites.
  - `test_recording_backoff.py`. The policy allows the repair agent to edit it.
  - `test_recording_channel_source.py` and `test_recording_direct_fetch.py`. `coach_api/run_recording_tests.py` runs both by name.
- `TUTOR_VIDEO_RECOVERY.md`. `.github/ci/video_worker_agents.py` and the repair prompt read it.

**Unblocked by:** the video worker owner agreeing a release that accepts both the old and new
paths, and changing `SOURCE_FILES`, the policy and the deployed hashes together.

## 5. Read by parity or snapshot fixtures

Parity tests compare these files' source with frozen fixtures, keyed by the root file name (for
example `"learner_directory.py:roster"`) or by an import line such as `from .X import`. Moving a
file breaks the comparison unless the fixture is updated too. The fixtures are shared controls
under AGENTS.md section 8.

- `archive_state.py`, `attendance_identity.py`, `calendar_holidays.py`, `catalogue_activity.py`,
  `country_calendars.py`, `course_pricing_schema.py`, `curriculum_names.py`,
  `delivery_calendar.py`, `home_summary.py`
- `ksb_coverage.py`, `ksb_mapping_placement.py`, `ksb_stats_reads.py`
- `learner_assignment_counts_sql.py`, `learner_assignments.py`, `learner_directory.py`,
  `learner_directory_details.py`, `learner_status_counts.py`, `learning_storage.py`
- `module_authoring_facts.py`, `module_merge.py`, `module_plan_rows.py`, `module_progress_metrics.py`
- `pptx_slides.py`, `programme_audit.py`, `programme_list.py`
- `quality.py`, `read_model.py`
- `schema_compat.py`, `schema_gate.py`, `session_overrides.py`, `session_results.py`
- `study_week_teams.py`, `versioning.py`, `weekly_schedule.py`

Several of these also have direct users in other apps. For example:

- `versioning` is used by `config/settings.py`.
- `schema_gate` is used by `quiz_api` and `coach_api`.
- `quality` is used by `system_audit`.

A line in `MOVED` (section 2) covers those users once the fixture question is settled.

**Unblocked by:** explicit approval to regenerate the affected fixtures, one module at a time.

How `programme_ksb_stats_batch` moved (2026-12-09, to `reporting/api/`): add it to `MOVED`,
repoint the callers in `curriculum_api`, and change only the `file` path in each fixture entry.
Leave the recorded hashes alone: they are evidence of the earlier source, and most already
differ from today's code. Every parity test must then end with exactly the result it had before.
`programme_audit` cannot move this way. `reporting/tests/parity/test_quality_assets_standalone.py`
builds `curriculum_api/<name>.py` from the keys of `quality_assets_snapshot.json`
(`"programme_audit.clean"` and so on), reads that file, and expects its relative `.catalogue` imports.
Moving it needs that test changed, and the test is a shared control. Tried and reverted 2026-12-09.
`record_snapshots` moved the same way (2026-12-09, to `catalogue/api/`); `test_record_snapshot_no_db.py`
loads it by path, so its path changed there too.

The other small candidates stay for now (checked 2026-12-09):

- `learner_directory`, `module_plan_rows`: parity tests read `<name>.py` from snapshot keys
  shaped `"<name>.py:<function>"`, as with `programme_audit`.
- `module_progress_metrics`: keyed by path in `approved_dev_source_deltas.json` and
  `canonical_dev_source_deltas.json`.
- `catalogue_activity`, `module_progress_metrics`, `module_plan_rows`: named in the dependency
  graph of `phase1f_tests/image/architecture_acceptance_profile.json` (the release gate).
- `test_pptx_svg_pictures_no_db.py`: named in the `coverage` lines of
  `catalogue/tests/parity/reconciled_contracts.json`.
- `pptx_slides`: imported by `views.py` (a Teams file), and `entry_composition_snapshot.json`
  records the line `from curriculum_api import pptx_slides` in `catalogue/api/adapters.py`.

Before a move, search the fixtures for keys shaped `"<name>.<function>"` or `"<name>.py:<function>"`,
and the release-gate profile for `curriculum_api.<name>`.

## 6. Read by path or name from other apps

| File | Read by |
|---|---|
| `attendance_link_policy.py` | `learner_api/teams_attendance.py` (a Teams file) and coach_api tests |
| `live_session_register.py` | `learner_api/teams_attendance.py`, `scripts/validate_live_session_register_postgres.py` |
| `module_hours.py` | `login/urls.py`, `scripts/test_module_hours_*_postgres.py` |
| `session_results_policy.py` | `coach_api/recordings_*.py`, `learner_api/teams_attendance.py` |
| `youtube_download.py` | `backend/docker-entrypoint.sh` |
| `video_uploads.py` | `mcp_api/tools/video.py`. It also has uncommitted edits from another session. |
| `run_content_cache_postgres_tests.py` | `scripts/test_canonical_ksb_content_postgres.py` (by path) |
| `test_learner_session_results_postgres.py` | `scripts/test_learner_session_results_postgres.py` (suite name) |
| `test_component_move_dates_no_db.py` | Itself: it parses the root `views.py` (a Teams file) next to it by path |
| `test_attendance_anonymous_rejoin_no_db.py` | Itself: it loads root modules from `Path(__file__).parent` under a stand-in package |
| `test_migration_reconciliation_no_db.py` | `scripts/rehearse_free_course_reconciliation.py`, `scripts/validate_migration_reconciliation.py` |

**Unblocked by:** the owning team changing their reference, or agreeing that it can be changed.

## 7. App-level tests and data that stay here on purpose

- `test_report_pending_migrations_no_db.py`, `test_retired_state_migration_postgres.py` and
  `test_schema_gate_no_db.py` test migrations and the startup schema gate for the whole app. No
  single context owns them.
- `module_hours_workflow.sql` is read by `migrations/0101_module_hours_workflows.py`.
- `QR_ATTENDANCE.md` is a handoff document that refers to itself by this path.
- `openapi_observed_shapes.json` has no reader in the tree. Ask its owner before moving or
  removing it.
