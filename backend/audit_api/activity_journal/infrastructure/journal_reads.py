"""SQL for the Learner Journal's Activity log: whether the revision table exists, the
month lock and open-month check, the locked rows of one learner-month, Aptem's preserved
LMS-component plan, and the pending and decided revisions.
"""
from __future__ import annotations

from decimal import Decimal

from audit_api.actual_hours.service import ServiceError
from learner_api.aptem_identity import APTEM_IDENTITY_CTES


MANUAL_ROWS = '"Learner"."learner_journal_rows"'
JOURNAL_REVISION = '"Learner"."manual_activity_hours_revision"'
ACTIVITIES = '"Last_audit"."activities"'
# Aptem's own plan components (name, type, planned hours, month).
# Aptem's own learning plan, as fetched: one JSON array of components per
# learner, each with a name, type, planned_hours and start/end dates. This is
# the only place the non-assignment components live — the assignments feed
# (Last_audit.learner_assignments) carries "Assignment" types only, so the
# "… - LMS Activity" rows an auditor sees in Aptem are missing from it.
HISTORICAL_COMPONENT_SOURCE = '"LMS".non_active_users'
LMS_COMPONENT_PATTERN = "%LMS%"


def journal_tables_present(cursor) -> bool:
    cursor.execute(
        """
        select count(*) from information_schema.tables
        where table_schema = 'Learner'
          and table_name = 'manual_activity_hours_revision'
        """
    )
    return bool(cursor.fetchone()[0])


def _dict_rows(cursor):
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def require_writable_month(cursor, learner_id: int, month: str):
    """Serialize revisions with finalization before taking journal row locks."""
    from learner_api.finalization_locks import lock_scopes
    from learner_api.manual_time_corrections import require_open_month
    from old_otjh.service import ServiceError as MonthError

    lock_scopes(cursor, [(learner_id, month)])
    cursor.execute('SELECT id,aptem_id FROM "Learner".learners WHERE id=%s', [learner_id])
    owner = cursor.fetchone()
    if owner is None:
        raise ServiceError('Learner not found.', status=404, code='not_found')

    def query(sql, params):
        cursor.execute(sql, params)
        return _dict_rows(cursor)

    try:
        require_open_month({'id': owner[0], 'aptem_id': owner[1]}, month, query=query)
    except MonthError as error:
        raise ServiceError('This monthly log is protected; no revision was changed.',
                           status=error.status, code=error.code) from error


def scope_rows(cursor, learner_id: int, month: str) -> list[dict]:
    cursor.execute(
        f"""
        select m.id, m.learner_id, m.month, m.category, m.title,
               m.activity_id, m.planned_hours, m.actual_hours, m.timestamp_label,
               m.accepted, a.configured_duration_min,
               a.quiz_id, a.reading_type, a.reading_iframe_url, a.reading_text_body
        from {MANUAL_ROWS} m
        left join {ACTIVITIES} a on a.activity_id = m.activity_id
        where m.learner_id = %s and m.month = %s and m.deleted_at is null
        order by m.category, m.id
        for update of m
        """,
        [learner_id, month],
    )
    return _dict_rows(cursor)


def lms_planned_hours(cursor, aptem_id: int, month: str):
    """Preserved historical LMS-component hours for this learner/month.

    Returns ``(total_hours, component_count)``. The plan is read as it stands —
    nothing here writes to it.
    """
    cursor.execute(
        f"""with {APTEM_IDENTITY_CTES}
        select coalesce(sum((component->>'planned_hours')::numeric), 0), count(*)
        from aptem_identity plan
        cross join lateral json_array_elements(plan.components_json) component
        where plan.aptem_id = %s and plan.source_kind = 'historical'
          and component->>'name' ilike %s
          and component->>'planned_hours' is not null
          and component->>'end_date' is not null
          and to_char((component->>'end_date')::date, 'YYYY-MM') = %s
        """,
        [aptem_id, LMS_COMPONENT_PATTERN, month],
    )
    total, count = cursor.fetchone()
    return Decimal(str(total or 0)), int(count or 0)


def lms_components(cursor, aptem_id: int, month: str) -> list:
    """The LMS components themselves, so the panel can show what was summed."""
    cursor.execute(
        f"""with {APTEM_IDENTITY_CTES}
        select component->>'name', (component->>'planned_hours')::numeric,
               component->>'end_date'
        from aptem_identity plan
        cross join lateral json_array_elements(plan.components_json) component
        where plan.aptem_id = %s and plan.source_kind = 'historical'
          and component->>'name' ilike %s
          and component->>'planned_hours' is not null
          and component->>'end_date' is not null
          and to_char((component->>'end_date')::date, 'YYYY-MM') = %s
        order by 1
        """,
        [aptem_id, LMS_COMPONENT_PATTERN, month],
    )
    return [{"name": name, "planned_hours": str(hours), "due_date": due}
            for name, hours, due in cursor.fetchall()]


def learner_hour_context(cursor, aptem_id: int) -> dict | None:
    """Learner totals and whether a verified component split is preserved."""
    cursor.execute(
        f"""with {APTEM_IDENTITY_CTES}
        select planned_hours, target_hours, completed_hours, source_kind,
               components_json is not null as component_allocation_available
        from aptem_identity where aptem_id=%s limit 1""",
        [aptem_id],
    )
    row = cursor.fetchone()
    if not row:
        return None
    return {
        "planned_hours": row[0], "target_hours": row[1], "completed_hours": row[2],
        "source_kind": row[3], "component_allocation_available": bool(row[4]),
    }


def pending(cursor, learner_id: int, month: str) -> list[dict]:
    cursor.execute(
        f"""
        select revision_id, row_id, category, previous_actual_hours, proposed_actual_hours,
               previous_planned_hours, proposed_planned_hours, planned_basis,
               round(proposed_actual_hours * 3600)::integer as proposed_seconds,
               basis, offset_minutes, offset_mode, proposed_by, proposed_at
        from {JOURNAL_REVISION}
        where learner_id = %s and selected_month = %s and status = 'pending'
          and exists (select 1 from {MANUAL_ROWS} m
                      where m.id = row_id and m.learner_id = {JOURNAL_REVISION}.learner_id
                        and m.deleted_at is null)
        order by row_id
        """,
        [learner_id, month],
    )
    return _dict_rows(cursor)


def history(cursor, learner_id: int, month: str, limit: int = 200) -> list[dict]:
    cursor.execute(
        f"""
        select revision_id, row_id, status, previous_actual_hours, proposed_actual_hours,
               basis, offset_minutes, offset_mode, proposed_by, proposed_at, decided_by, decided_at
        from {JOURNAL_REVISION}
        where learner_id = %s and selected_month = %s
        order by revision_id desc limit %s
        """,
        [learner_id, month, limit],
    )
    return _dict_rows(cursor)
