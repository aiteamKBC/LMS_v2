"""One plan activity's detail for the ledger drawer, and the LMS material id a plan
material points at.
"""

from manual_audit_api.plan_overlay.domain.plan_values import (
    _ksbs_dict,
    _resolve_date,
    activity_content_url,
    parse_plan_key,
)
from manual_audit_api.plan_overlay.infrastructure.plan_storage import _ensure_ready


def plan_activity_detail(cursor, activity_key):
    """ActivityDetail-shaped payload for one plan activity (participants view).

    Only ACTIVE groups resolve here — draft/archived plans never reach the
    journals, so their activities must not resolve from journal-facing URLs
    either (the /plan/* endpoints serve the builder itself).
    """
    _ensure_ready(cursor)
    activity_key = parse_plan_key(activity_key)
    if not activity_key:
        return None
    cursor.execute(
        '''
        select a.activity_key, a.group_id, g.name, a.category, a.title, a.subtitle,
               a.material_ref, a.planned_hours, a.week_slot, a.ksbs, a.included,
               m.calendar_month, m.anchor_date, a.planned_date, a.month_index
        from "Manual_audit".plan_activities a
        join "Manual_audit".plan_groups g on g.id = a.group_id and g.status = 'active'
        left join "Manual_audit".plan_months m
          on m.group_id = a.group_id and m.month_index = a.month_index
        where a.activity_key = %s
        ''',
        [activity_key],
    )
    head = cursor.fetchone()
    if not head:
        return None
    (key, group_id, group_name, category, title, subtitle, material_ref,
     planned_hours, week_slot, ksbs, included, calendar_month, anchor_date,
     planned_date, _month_index) = head

    cursor.execute(
        '''
        select pm.aptem_id, pm.learner_name,
               p.status, p.completion_date, p.actual_hours, p.attendance_status,
               p.quiz_attempted, p.quiz_passed, p.reading_viewed, p.rejected,
               md.planned_date as member_date,
               mm.calendar_month as member_month,
               mm.anchor_date as member_anchor
        from "Manual_audit".plan_group_members pm
        left join "Manual_audit".plan_learner_progress p
          on p.aptem_id = pm.aptem_id and p.activity_key = %s and p.archived_at is null
        left join "Manual_audit".plan_member_dates md
          on md.group_id = pm.group_id and md.aptem_id = pm.aptem_id and md.activity_key = %s
        left join "Manual_audit".plan_member_months mm
          on mm.group_id = pm.group_id and mm.aptem_id = pm.aptem_id and mm.month_index = %s
        left join "Manual_audit".plan_activity_exemptions x
          on x.activity_key = %s and x.aptem_id = pm.aptem_id
        where pm.group_id = %s and pm.left_at is null and x.aptem_id is null
        order by lower(coalesce(pm.learner_name, '')), pm.aptem_id
        ''',
        [activity_key, activity_key, _month_index, activity_key, group_id],
    )
    participants = []
    completed_count = 0
    for row in cursor.fetchall():
        (aptem_id, learner_name, status, completion_date, actual_hours,
         attendance_status, quiz_attempted, quiz_passed, reading_viewed,
         rejected, member_date, member_month, member_anchor) = row
        has_progress = status is not None and not rejected
        completed = has_progress and status == "completed"
        if completed:
            completed_count += 1
        # Each learner's own training-plan month wins over the group month.
        date = completion_date or _resolve_date(
            member_date, planned_date, member_anchor or anchor_date,
            member_month or calendar_month, week_slot,
        )
        if category == "attendance":
            display = "" if not has_progress or attendance_status is None else (
                "attended" if attendance_status in {"attended", "makeup"} else "not attended"
            )
        else:
            display = "input" if has_progress and actual_hours else ""
        participants.append({
            "learner_id": aptem_id,
            "learner_name": learner_name or f"Learner {aptem_id}",
            "found_as": category,
            "activity": title,
            "completed": completed,
            "reading_completed": bool(reading_viewed) if has_progress and reading_viewed is not None else None,
            "quiz_attempted": bool(quiz_attempted) if has_progress and quiz_attempted is not None else None,
            "quiz_passed": bool(quiz_passed) if has_progress and quiz_passed is not None else None,
            "actual": float(actual_hours) if has_progress and actual_hours is not None else None,
            "planned": float(planned_hours) if planned_hours is not None else None,
            "reporting_method": "Manual plan",
            "month": member_month or calendar_month,
            "date": date.isoformat() if date else None,
            "timestamp_from": None,
            "timestamp_to": None,
            "timestamp_display": display,
            "status": status or "planned",
            "item_title": None,
            "group_id": group_id,
            "group_name": group_name,
        })

    iframe_url = None
    has_reading = has_quiz = False
    if material_ref and material_ref.startswith("lms:"):
        try:
            lms_id = int(material_ref[4:])
        except ValueError:
            lms_id = None
        if lms_id is not None:
            cursor.execute(
                '''
                select video_iframe_url, reading_iframe_url, reading_type,
                       reading_text_body, quiz_id
                from "Manual_audit".activities where activity_id = %s
                ''',
                [lms_id],
            )
            catalog = cursor.fetchone()
            if catalog:
                iframe_url = activity_content_url(catalog[0], catalog[1], catalog[2])
                has_reading = bool(catalog[1] or catalog[3])
                has_quiz = catalog[4] is not None

    return {
        "source": "Manual_audit",
        "plan": True,
        "component_id": f"plan:{key}",
        "source_activity_id": str(key),
        "group_id": group_id,
        "group_name": group_name,
        "included": bool(included),
        "activity": title,
        "activity_subtitle": subtitle,
        "category": category,
        "material_ref": material_ref,
        "iframe_url": iframe_url,
        "has_reading": has_reading,
        "has_quiz": has_quiz,
        "ksbs": _ksbs_dict(ksbs),
        "participant_count": len(participants),
        "completed_count": completed_count,
        "reading_completed_count": sum(1 for p in participants if p["reading_completed"]),
        "quiz_attempted_count": sum(1 for p in participants if p["quiz_attempted"]),
        "quiz_completed_count": sum(1 for p in participants if p["quiz_passed"]),
        "items": [],
        "item_count": 0,
        "participants": participants,
        "groups": [{
            "group_id": group_id,
            "group_name": group_name,
            "participant_count": len(participants),
            "participants": participants,
        }],
    }


def resolve_plan_material_lms_id(cursor, activity_key):
    """The catalog activity_id behind a plan row's lms: ref (quiz viewer)."""
    _ensure_ready(cursor)
    activity_key = parse_plan_key(activity_key)
    if not activity_key:
        return None
    cursor.execute(
        '''
        select a.material_ref
        from "Manual_audit".plan_activities a
        join "Manual_audit".plan_groups g on g.id = a.group_id and g.status = 'active'
        where a.activity_key = %s
        ''',
        [activity_key],
    )
    row = cursor.fetchone()
    ref = row[0] if row else None
    if ref and ref.startswith("lms:"):
        try:
            return int(ref[4:])
        except ValueError:
            return None
    return None
