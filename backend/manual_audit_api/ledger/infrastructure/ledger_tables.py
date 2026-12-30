"""Manual_audit tables, the OTJH join, the connection and row helpers.

Moved from manual_audit_api/ledger_views.py unchanged.
"""
from django.db import connections


CONNECTION_ALIAS = "audit"
# Keep every mixed-case schema reference in one place.  The mirror is created
# outside this Django project, so these are intentionally unmanaged SQL tables.
LEARNERS = '"Manual_audit"."learners"'
GROUPS = '"Manual_audit"."groups"'
GROUP_LEARNERS = '"Manual_audit"."group_learners"'
ACTIVITIES = '"Manual_audit"."activities"'
ACTIVITY_RESULTS = '"Manual_audit"."activity_results"'
LEARNER_ATTENDANCE = '"Manual_audit"."learner_attendance"'
# Per-activity OTJH hours mapped by the fetch-evidence pipeline (planned + actual
# with reporting method + timestamps). Keyed (learner_id, kind, ref); ref = the
# LMS activity_id (video/audio/reading_quiz) or the attendance source_key.
ACTIVITY_PLANNED_HOURS = '"Manual_audit"."activity_planned_hours"'
ACTIVITY_ACTUAL_HOURS = '"Manual_audit"."activity_actual_hours"'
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
    """Use the dedicated audit alias, falling back for minimal test setups."""
    alias = CONNECTION_ALIAS if CONNECTION_ALIAS in connections.databases else "default"
    return connections[alias]


def _dict_rows(cursor):
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _overlay_touched_ids(cursor, aptem_id):
    """Ids of this learner's rows an auditor overlay references (or none)."""
    cursor.execute("SELECT to_regclass('\"Manual_audit\".\"activity_overrides\"')")
    if cursor.fetchone()[0] is None:
        return frozenset()
    cursor.execute(
        'SELECT activity_id FROM "Manual_audit"."activity_overrides" WHERE aptem_id = %s',
        [aptem_id],
    )
    return frozenset(str(row[0]) for row in cursor.fetchall())
