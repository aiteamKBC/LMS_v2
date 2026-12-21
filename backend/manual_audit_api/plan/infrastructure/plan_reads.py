"""Read learners, groups, months, members, activities and memberships of a plan.

Moved from manual_audit_api/plan_views.py unchanged.
"""
from learner_api.aptem_identity import CURRENT_APTEM_IDENTITY_CTE
from manual_audit_api.common import normalize_lms_category
from manual_audit_api.plan.domain.plan_inputs import _json_or_none, _month_label
from manual_audit_api.plan_projection import _ksbs_dict


def _learner_rows(cur, aptem_ids):
    """aptem_id -> (name, email) from the mirror; missing ids are absent."""
    if not aptem_ids:
        return {}
    cur.execute(
        '''
        select aptem_id, learner_name, learner_email
        from "Manual_audit".learners where aptem_id = any(%s)
        ''',
        [list({int(item) for item in aptem_ids})],
    )
    return {row[0]: (row[1], row[2]) for row in cur.fetchall()}


def _signed_warnings(cur, aptem_ids, months):
    """[(learner_id, report_month)] that already carry a signature."""
    ids = [str(item) for item in aptem_ids if item is not None]
    months = [month for month in months if month]
    if not ids or not months:
        return []
    cur.execute(
        '''
        select distinct learner_id, report_month
        from "Manual_audit".monthly_audit_signoffs
        where learner_id = any(%s) and report_month = any(%s) and signed_at is not null
        ''',
        [ids, months],
    )
    return [{"aptem_id": row[0], "month": row[1]} for row in cur.fetchall()]


def _group_row(cur, group_id):
    cur.execute(
        '''
        select id, name, kind, programme_id, programme_name, status, start_month,
               created_by, created_at, updated_by, updated_at, aptem_group
        from "Manual_audit".plan_groups where id = %s
        ''',
        [group_id],
    )
    return cur.fetchone()


def _months_payload(cur, group_id):
    cur.execute(
        '''
        select month_index, calendar_month, label, anchor_date
        from "Manual_audit".plan_months where group_id = %s order by month_index
        ''',
        [group_id],
    )
    return [
        {
            "month_index": row[0],
            "calendar_month": row[1],
            "label": row[2] or _month_label(row[1]),
            "anchor_date": row[3].isoformat() if row[3] else None,
        }
        for row in cur.fetchall()
    ]


def _members_payload(cur, group_id):
    cur.execute(
        '''
        select aptem_id, learner_name, learner_email, joined_at
        from "Manual_audit".plan_group_members
        where group_id = %s and left_at is null
        order by lower(coalesce(learner_name, '')), aptem_id
        ''',
        [group_id],
    )
    return [
        {
            "aptem_id": row[0],
            "name": row[1],
            "email": row[2],
            "joined_at": row[3].isoformat() if row[3] else None,
        }
        for row in cur.fetchall()
    ]


def _activities_payload(cur, group_id):
    cur.execute(
        '''
        select a.activity_key, a.month_index, a.week_slot, a.position, a.category,
               a.title, a.subtitle, a.material_ref, a.planned_hours, a.planned_date,
               a.included, a.ksbs, a.updated_by, a.updated_at,
               coalesce(x.exempted, '{}') as exempted, a.bundle_refs
        from "Manual_audit".plan_activities a
        left join (
            select activity_key, array_agg(aptem_id) as exempted
            from "Manual_audit".plan_activity_exemptions group by activity_key
        ) x on x.activity_key = a.activity_key
        where a.group_id = %s
        order by a.month_index, a.week_slot, a.position, a.created_at
        ''',
        [group_id],
    )
    return [
        {
            "activity_key": str(row[0]),
            "month_index": row[1],
            "week_slot": row[2],
            "position": row[3],
            "category": (
                normalize_lms_category(row[4], row[5])
                if str(row[7] or "").startswith("lms:") else row[4]
            ),
            "title": row[5],
            "subtitle": row[6],
            "material_ref": row[7],
            "planned_hours": float(row[8]) if row[8] is not None else 0.0,
            "planned_date": row[9].isoformat() if row[9] else None,
            "included": bool(row[10]),
            # jsonb may surface as str depending on the driver adapter — the
            # KSB editor needs a real object or it silently shows 0 KSBs.
            "ksbs": _ksbs_dict(row[11]),
            "updated_by": row[12],
            "updated_at": row[13].isoformat() if row[13] else None,
            "exempted": list(row[14] or []),
            "bundle_refs": _json_or_none(row[15]),
        }
        for row in cur.fetchall()
    ]


def _aptem_group_learners(cur, programme_name, aptem_group):
    """Current cohort learners for one normalized programme/group pair."""
    cur.execute(
        f'''with {CURRENT_APTEM_IDENTITY_CTE}
        select l.aptem_id, l.learner_name, l.learner_email
        from current_aptem_identity identity
        join "Manual_audit".learners l on l.aptem_id = identity.aptem_id
        where btrim(identity.programme_name) = %s and btrim(identity.group_name) = %s
        order by l.learner_name
        ''',
        [programme_name, aptem_group],
    )
    return cur.fetchall()


def _lms_group_learners(cur, lms_group_id, programme_name=None):
    """Aptem-linked learners of one mirror LMS group.

    LMS groups mix learners from several programme-name variants; when the
    creation flow picked a programme first, only ITS learners are assigned
    (matching the programme -> groups -> its learners cascade).
    """
    condition = "and l.programme_name = %s" if programme_name else ""
    params = [lms_group_id] + ([programme_name] if programme_name else [])
    cur.execute(
        f'''
        select distinct l.aptem_id, l.learner_name, l.learner_email
        from "Manual_audit".group_learners gl
        join "Manual_audit".learners l on l.learner_id = gl.learner_id
        where gl.group_id = %s and l.aptem_id is not null {condition}
        order by l.learner_name
        ''',
        params,
    )
    return cur.fetchall()


def _group_calendar_months(cur, group_id, month_indexes):
    if not month_indexes:
        return {}
    cur.execute(
        '''
        select month_index, calendar_month from "Manual_audit".plan_months
        where group_id = %s and month_index = any(%s)
        ''',
        [group_id, list(set(month_indexes))],
    )
    return {row[0]: row[1] for row in cur.fetchall()}


def _active_member_ids(cur, group_id):
    cur.execute(
        'select aptem_id from "Manual_audit".plan_group_members where group_id = %s and left_at is null',
        [group_id],
    )
    return [row[0] for row in cur.fetchall()]


def _activity_group_and_month(cur, activity_key):
    cur.execute(
        '''
        select a.group_id, m.calendar_month
        from "Manual_audit".plan_activities a
        left join "Manual_audit".plan_months m
          on m.group_id = a.group_id and m.month_index = a.month_index
        where a.activity_key = %s
        ''',
        [activity_key],
    )
    return cur.fetchone()


def _active_membership_set(cur, group_id, aptem_ids):
    """The subset of aptem_ids that are active members of the group."""
    if not aptem_ids:
        return set()
    cur.execute(
        '''
        select aptem_id from "Manual_audit".plan_group_members
        where group_id = %s and aptem_id = any(%s) and left_at is null
        ''',
        [group_id, list(set(aptem_ids))],
    )
    return {row[0] for row in cur.fetchall()}


_SLUG_SQL = (
    "coalesce(nullif(btrim(regexp_replace(lower(btrim(coalesce({column}, ''))), "
    "'[^a-z0-9]+', '-', 'g'), '-'), ''), 'unnamed')"
)
