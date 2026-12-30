"""The read-only ``Last_audit`` mirror: connection alias, table names, the OTJH hours join, the cohort cache, row helpers and the duration SQL.

Moved from audit_api/last_audit_ledger_views.py unchanged.
"""
from audit_api.db_source import resolve
from django.db import connections


CONNECTION_ALIAS = "audit"
# The unfiltered cohort answer changes only when the mirror re-syncs, yet the
# journal/search pages request it on every visit and Neon takes seconds to
# aggregate it (~300k activity rows -> 1.3MB). Serve repeats from memory,
# pre-serialized so the 1.3MB is not re-encoded on every hit.
# Keyed by database source so the live workspace and the HOURS-TEST clone
# never serve each other's cohort.
_COHORT_CACHE_TTL_SECONDS = 300
_cohort_cache = {}
# Keep every mixed-case schema reference in one place.  The mirror is created
# outside this Django project, so these are intentionally unmanaged SQL tables.
LEARNERS = '"Last_audit"."learners"'
GROUPS = '"Last_audit"."groups"'
GROUP_LEARNERS = '"Last_audit"."group_learners"'
ACTIVITIES = '"Last_audit"."activities"'
ACTIVITY_RESULTS = '"Last_audit"."activity_results"'
LEARNER_ATTENDANCE = '"Last_audit"."learner_attendance"'
# Per-activity OTJH hours mapped by the fetch-evidence pipeline (planned + actual
# with reporting method + timestamps). Keyed (learner_id, kind, ref); ref = the
# LMS activity_id (video/audio/reading_quiz) or the attendance source_key.
ACTIVITY_PLANNED_HOURS = '"Last_audit"."activity_planned_hours"'
ACTIVITY_ACTUAL_HOURS = '"Last_audit"."activity_actual_hours"'
# LEFT JOIN fragment shared by the per-learner feed and the cross-learner view,
# so every learner's row carries their own planned / actual / method / timestamp.
_OTJH_JOIN = f"""
    LEFT JOIN {ACTIVITY_PLANNED_HOURS} ph
           ON ph.learner_id = r.learner_id AND ph.ref = r.activity_id::text
    LEFT JOIN {ACTIVITY_ACTUAL_HOURS} ah
           ON ah.learner_id = r.learner_id AND ah.ref = r.activity_id::text
"""
_OTJH_COLS = ("ph.planned_hours AS otjh_planned, ah.actual_hours AS otjh_actual, "
              "ah.reporting_method AS otjh_method, ah.timestamp_label AS otjh_timestamp, "
              "ah.start_time AS otjh_from, ah.end_time AS otjh_to")


def _connection():
    """The audit connection for this request — the live branch, or the clone
    when the request came in under the HOURS-TEST mount."""
    return connections[resolve(CONNECTION_ALIAS)]


def _dict_rows(cursor):
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _duration_min_sql(alias=""):
    """SQL for configured_duration_min with the audio fallback.  The ingestion
    pipeline stores audio durations only inside raw->audio, never on the
    column, so the column alone is NULL for every audio activity.  The regex
    guard keeps a malformed raw value from failing the whole query."""
    prefix = f"{alias}." if alias else ""
    json_path = f"{prefix}raw #>> '{{audio,configured_duration_min}}'"
    return (
        f"COALESCE({prefix}configured_duration_min, "
        f"(CASE WHEN {json_path} ~ '^[0-9]+(\\.[0-9]+)?$' THEN {json_path} END)::numeric)"
    )
