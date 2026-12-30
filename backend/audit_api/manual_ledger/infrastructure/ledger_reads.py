"""Read learners, groups, modules and durations the ledger needs.

Moved from audit_api/manual_ledger_views.py unchanged.
"""
import psycopg
from psycopg.rows import dict_row

from audit_api.db_source import resolve
from audit_api.last_audit_ledger_views import (
    ACTIVITIES,
    GROUPS,
    LEARNERS,
    LEARNER_ATTENDANCE,
    _dict_rows,
    _duration_min_sql,
)
from audit_api.manual_ledger.domain.ledger_rules import _num
from audit_api.learner_audit.infrastructure.source_connections import _kbc_attendance_connection_string
from django.db import connections
from learner_api.aptem_identity import APTEM_IDENTITY_CTES


def _load_learner(cursor, aptem_id):
    cursor.execute(
        f"""WITH {APTEM_IDENTITY_CTES}
        SELECT COALESCE(identity.aptem_id, audit.aptem_id) AS aptem_id,
               COALESCE(identity.learner_id, audit.learner_id) AS learner_id,
               COALESCE(NULLIF(identity.full_name, ''), audit.learner_name) AS learner_name,
               COALESCE(NULLIF(identity.email, ''), audit.learner_email) AS learner_email,
               COALESCE(NULLIF(identity.programme_name, ''), audit.programme_name) AS programme_name,
               COALESCE(NULLIF(identity.programme_status, ''), audit.programme_status) AS programme_status,
               COALESCE(NULLIF(identity.coach_name, ''), audit.coach_name) AS coach_name,
               COALESCE(NULLIF(identity.coach_email, ''), audit.coach_email) AS coach_email,
               CASE WHEN identity.aptem_id IS NOT NULL
                    THEN identity.planned_hours ELSE audit.planned_hours_total END AS planned_hours_total,
               COALESCE(audit.planned_hours_monthly, monthly.planned_hours_monthly, '{{}}'::jsonb)
                    AS planned_hours_monthly,
               identity.start_date AS programme_start_date
        FROM (SELECT %s::bigint AS aptem_id) requested
        LEFT JOIN aptem_identity identity ON identity.aptem_id=requested.aptem_id
        LEFT JOIN {LEARNERS} audit ON audit.aptem_id=requested.aptem_id
        LEFT JOIN fetching_evidence.learner_hours_monthly monthly
          ON monthly.learner_id=requested.aptem_id
        WHERE identity.aptem_id IS NOT NULL OR audit.aptem_id IS NOT NULL
        LIMIT 1
        """,
        [aptem_id],
    )
    rows = _dict_rows(cursor)
    return rows[0] if rows else None


def _group_names(cursor, group_ids):
    """Course (LMS group) names for the rows, one round trip."""
    ids = sorted({int(value) for value in group_ids if value is not None})
    if not ids:
        return {}
    cursor.execute(f"SELECT group_id, group_name FROM {GROUPS} WHERE group_id = ANY(%s)", [ids])
    return {int(item["group_id"]): item["group_name"] for item in _dict_rows(cursor)}


def _attendance_modules(cursor, source_refs):
    """Register module per attendance row, keyed by the att: source key."""
    keys = sorted({ref[4:] for ref in source_refs if ref and ref.startswith("att:")})
    if not keys:
        return {}
    cursor.execute(
        f"SELECT source_key, module FROM {LEARNER_ATTENDANCE} WHERE source_key = ANY(%s)",
        [keys],
    )
    return {item["source_key"]: item.get("module") for item in _dict_rows(cursor)}


def _activity_durations(cursor, activity_ids):
    """Configured LMS media durations keyed by activity id, one round trip.

    Audio durations historically live only in ``raw.audio``; using the shared
    SQL expression keeps saved journal rows consistent with the retrieve flow.
    """
    ids = sorted({int(value) for value in activity_ids if value is not None})
    if not ids:
        return {}
    cursor.execute(
        f"""
        SELECT activity_id, {_duration_min_sql()} AS configured_duration_min
        FROM {ACTIVITIES}
        WHERE activity_id = ANY(%s)
        """,
        [ids],
    )
    return {
        int(item["activity_id"]): _num(item.get("configured_duration_min"))
        for item in _dict_rows(cursor)
    }


def _source_attendance_rows(aptem_id):
    """This learner's register rows straight from the ORIGINAL
    ``AiTeamKBC public.kbc_attendance`` table — the mirror is not consulted, so
    the dropdown always shows what the register holds right now."""
    dsn = _kbc_attendance_connection_string()
    if not dsn:
        return None
    with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=10) as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT "key" AS source_key, date AS attendance_date,
                       "Attendance" AS attendance_value, attendance_status,
                       module, lecture_name, activity AS activity_hours
                FROM public.kbc_attendance
                WHERE "ID" = %s AND "key" IS NOT NULL
                ORDER BY date DESC NULLS LAST, "key"
                """,
                [aptem_id],
            )
            return cursor.fetchall()


def _month_is_signed_off(aptem_id, month):
    """A month is locked once BOTH roles hold a live signature — mirrors the
    journal's own "signed" state (removal upserts an empty signature, so test
    emptiness, not row existence). Errors read as "not signed" so a missing
    table never blocks the journal."""
    # Transition signatures attest a review and must not lock shared imports.
    try:
        with connections[resolve("enrolment")].cursor() as cursor:
            cursor.execute(
                """
                SELECT count(DISTINCT signer_role)
                FROM "Audit"."monthly_audit_signoffs"
                WHERE learner_id = %s AND report_month = %s
                  AND coalesce(signature_data, '') <> ''
                  AND coalesce(audit_version, '') <> 'old-otjh-transition-v1'
                """,
                [str(aptem_id), month],
            )
            row = cursor.fetchone()
            return bool(row and int(row[0]) >= 2)
    except Exception:
        return False
