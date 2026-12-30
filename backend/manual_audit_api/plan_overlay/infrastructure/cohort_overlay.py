"""Plan aggregates for the cohort response: planned hours and counts per learner and month,
less the mirror attendance hours and LMS rows a plan claims.
"""

from manual_audit_api.plan_overlay.infrastructure.plan_storage import _SLUG_SQL, _ensure_ready


_PLAN_AGGREGATE_SQL = '''
    select pm.aptem_id,
           coalesce(mm.calendar_month, m.calendar_month) as calendar_month,
           count(*) as activity_count,
           coalesce(sum(a.planned_hours), 0) as planned,
           coalesce(sum(p.actual_hours) filter (
               where p.status = 'completed' and not coalesce(p.rejected, false)
                 and p.archived_at is null
           ), 0) as actual,
           coalesce(sum(p.actual_hours) filter (
               where p.status = 'completed' and not coalesce(p.rejected, false)
                 and p.archived_at is null and a.category = 'attendance'
           ), 0) as att_actual,
           coalesce(sum(p.actual_hours) filter (
               where p.status = 'completed' and not coalesce(p.rejected, false)
                 and p.archived_at is null and a.category = 'assignment'
           ), 0) as asg_actual,
           coalesce(sum(p.actual_hours) filter (
               where p.status = 'completed' and not coalesce(p.rejected, false)
                 and p.archived_at is null and a.category in ('video', 'audio')
           ), 0) as media_actual,
           coalesce(sum(p.actual_hours) filter (
               where p.status = 'completed' and not coalesce(p.rejected, false)
                 and p.archived_at is null and a.category = 'reading+quiz'
           ), 0) as bundle_actual,
           coalesce(sum(p.actual_hours) filter (
               where p.status = 'not_accepted' and not coalesce(p.rejected, false)
                 and p.archived_at is null
           ), 0) as not_accepted
    from "Manual_audit".plan_activities a
    join "Manual_audit".plan_groups g on g.id = a.group_id and g.status = 'active'
    join "Manual_audit".plan_months m
      on m.group_id = a.group_id and m.month_index = a.month_index
    join "Manual_audit".plan_group_members pm
      on pm.group_id = a.group_id and pm.left_at is null
    left join "Manual_audit".plan_member_months mm
      on mm.group_id = a.group_id and mm.aptem_id = pm.aptem_id
     and mm.month_index = a.month_index
    left join "Manual_audit".plan_activity_exemptions x
      on x.activity_key = a.activity_key and x.aptem_id = pm.aptem_id
    left join "Manual_audit".plan_learner_progress p
      on p.aptem_id = pm.aptem_id and p.activity_key = a.activity_key
    where a.included and x.aptem_id is null
    group by pm.aptem_id, coalesce(mm.calendar_month, m.calendar_month)
'''
# Attendance hours already counted in the mirror month buckets for sessions a
# plan row claims — subtracted so the month never double-counts a session.
# The claims CTE mirrors the per-learner feed's claim rules exactly: active
# group, included activity, member not exempted, ANY category with a session
# ref — and DISTINCT so two plan rows claiming the same session subtract once.
_CLAIMED_ATTENDANCE_SQL = f'''
    with claims as (
        select distinct pm.aptem_id, a.material_ref
        from "Manual_audit".plan_activities a
        join "Manual_audit".plan_groups g on g.id = a.group_id and g.status = 'active'
        join "Manual_audit".plan_group_members pm
          on pm.group_id = a.group_id and pm.left_at is null
        left join "Manual_audit".plan_activity_exemptions x
          on x.activity_key = a.activity_key and x.aptem_id = pm.aptem_id
        where a.included and a.material_ref like 'session:%%'
          and x.aptem_id is null
    )
    select c.aptem_id,
           to_char(la.attendance_date, 'YYYY-MM') as month,
           coalesce(sum(la.activity_hours), 0) as hours,
           count(*) as row_count
    from claims c
    join "Manual_audit".learner_attendance la
      on la.aptem_id = c.aptem_id
     and c.material_ref = 'session:' || {_SLUG_SQL.format(column='la.module')}
                          || ':' || to_char(la.attendance_date, 'YYYY-MM-DD')
    group by c.aptem_id, to_char(la.attendance_date, 'YYYY-MM')
'''
# Mirror LMS rows a plan claims still sit inside the cohort's activity_count —
# counted here (same claim rules) so the counter matches the deduped feed.
_CLAIMED_LMS_COUNT_SQL = '''
    with claims as (
        select distinct pm.aptem_id,
               cast(substring(a.material_ref from 5) as bigint) as lms_id
        from "Manual_audit".plan_activities a
        join "Manual_audit".plan_groups g on g.id = a.group_id and g.status = 'active'
        join "Manual_audit".plan_group_members pm
          on pm.group_id = a.group_id and pm.left_at is null
        left join "Manual_audit".plan_activity_exemptions x
          on x.activity_key = a.activity_key and x.aptem_id = pm.aptem_id
        where a.included and a.material_ref ~ '^lms:[0-9]+$'
          and x.aptem_id is null
        union
        -- Bundled reading+quiz materials claim their mirror rows too.
        select distinct pm.aptem_id,
               cast(substring(b.entry ->> 'ref' from 5) as bigint) as lms_id
        from "Manual_audit".plan_activities a
        join "Manual_audit".plan_groups g on g.id = a.group_id and g.status = 'active'
        join "Manual_audit".plan_group_members pm
          on pm.group_id = a.group_id and pm.left_at is null
        cross join lateral jsonb_array_elements(a.bundle_refs) as b(entry)
        left join "Manual_audit".plan_activity_exemptions x
          on x.activity_key = a.activity_key and x.aptem_id = pm.aptem_id
        where a.included and a.bundle_refs is not null
          and (b.entry ->> 'ref') ~ '^lms:[0-9]+$'
          and x.aptem_id is null
    )
    select c.aptem_id, count(*)
    from claims c
    join "Manual_audit".learners l on l.aptem_id = c.aptem_id
    join "Manual_audit".activity_results r
      on r.learner_id = l.learner_id and r.activity_id = c.lms_id
    group by c.aptem_id
'''


def plan_cohort_overlay(cursor):
    """Aggregates keyed by aptem_id for the cohort merge.

    Returns {aptem_id: {"months": {month: bucket}, "activity_count": int,
    "claimed": {month: hours}, "claimed_rows": int}}.
    """
    _ensure_ready(cursor)
    cursor.execute(_PLAN_AGGREGATE_SQL)
    overlay = {}
    for row in cursor.fetchall():
        (aptem_id, month, activity_count, planned, actual, att, asg,
         media, bundle, not_accepted) = row
        entry = overlay.setdefault(
            aptem_id, {"months": {}, "activity_count": 0, "claimed": {}, "claimed_rows": 0},
        )
        entry["activity_count"] += int(activity_count)
        entry["months"][month] = {
            "planned": float(planned),
            "actual": float(actual),
            "att_actual": float(att),
            "asg_actual": float(asg),
            "media_actual": float(media),
            "bundle_actual": float(bundle),
            "not_accepted": float(not_accepted),
        }
    cursor.execute(_CLAIMED_ATTENDANCE_SQL)
    for aptem_id, month, hours, row_count in cursor.fetchall():
        entry = overlay.get(aptem_id)
        if entry is not None:
            entry["claimed"][month] = float(hours)
            entry["claimed_rows"] += int(row_count)
    cursor.execute(_CLAIMED_LMS_COUNT_SQL)
    for aptem_id, row_count in cursor.fetchall():
        entry = overlay.get(aptem_id)
        if entry is not None:
            entry["claimed_rows"] += int(row_count)
    return overlay
