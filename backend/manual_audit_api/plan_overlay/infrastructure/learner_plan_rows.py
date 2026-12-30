"""One learner's plan rows in the ledger's LiveActivity shape, filtered by month, category
and search.
"""

import json

from manual_audit_api.common import normalize_lms_category
from manual_audit_api.plan_overlay.domain.plan_values import (
    _ksbs_dict,
    _month_label,
    _resolve_date,
    activity_content_url,
)
from manual_audit_api.plan_overlay.infrastructure.plan_storage import _ensure_ready


_PLAN_ROWS_SQL = '''
    select a.activity_key, a.group_id, g.name as group_name, a.month_index,
           a.week_slot, a.position, a.category, a.title, a.subtitle,
           a.material_ref, a.planned_hours, a.planned_date, a.ksbs,
           coalesce(mm.calendar_month, m.calendar_month) as calendar_month,
           coalesce(mm.anchor_date, m.anchor_date) as anchor_date,
           md.planned_date as member_date,
           p.status as progress_status, p.completion_date, p.actual_hours,
           p.attendance_status, p.quiz_attempted, p.quiz_passed,
           p.reading_viewed, p.note, p.timestamp_from, p.timestamp_to,
           p.rejected,
           cat.video_iframe_url, cat.reading_iframe_url, cat.reading_type,
           cat.quiz_id as catalog_quiz_id, cat.reading_text_body,
           l.learner_name, a.created_at, a.bundle_refs
    from "Manual_audit".plan_activities a
    join "Manual_audit".plan_groups g
      on g.id = a.group_id and g.status = 'active'
    join "Manual_audit".plan_group_members pm
      on pm.group_id = a.group_id and pm.aptem_id = %(aptem_id)s and pm.left_at is null
    join "Manual_audit".plan_months m
      on m.group_id = a.group_id and m.month_index = a.month_index
    left join "Manual_audit".plan_member_months mm
      on mm.group_id = a.group_id and mm.aptem_id = %(aptem_id)s
     and mm.month_index = a.month_index
    left join "Manual_audit".plan_member_dates md
      on md.group_id = a.group_id and md.aptem_id = %(aptem_id)s
     and md.activity_key = a.activity_key
    left join "Manual_audit".plan_learner_progress p
      on p.aptem_id = %(aptem_id)s and p.activity_key = a.activity_key
     and p.archived_at is null
    left join "Manual_audit".plan_activity_exemptions x
      on x.activity_key = a.activity_key and x.aptem_id = %(aptem_id)s
    left join "Manual_audit".activities cat
      on a.material_ref = 'lms:' || cat.activity_id::text
    left join "Manual_audit".learners l on l.aptem_id = %(aptem_id)s
    where a.included and x.aptem_id is null
    order by m.calendar_month, a.week_slot, a.position, a.created_at
'''


def _plan_row_payload(row, aptem_id):
    (
        activity_key, group_id, group_name, _month_index, week_slot, _position,
        category, title, subtitle, material_ref, planned_hours, planned_date,
        ksbs, calendar_month, anchor_date, member_date, progress_status,
        completion_date, actual_hours, attendance_status, quiz_attempted,
        quiz_passed, reading_viewed, note, timestamp_from, timestamp_to,
        rejected, video_iframe_url, reading_iframe_url, reading_type,
        catalog_quiz_id, reading_text_body, learner_name, created_at,
        bundle_refs,
    ) = row
    if isinstance(bundle_refs, str):
        try:
            bundle_refs = json.loads(bundle_refs)
        except ValueError:
            bundle_refs = None
    if not isinstance(bundle_refs, list):
        bundle_refs = None

    # Old plans may retain the category supplied by a stale mirror.  Correct
    # only catalogue-backed rows; a manually authored video is left exactly as
    # the auditor entered it.
    if material_ref and material_ref.startswith("lms:"):
        category = normalize_lms_category(category, title)

    # A rejected suggestion means "treat as nothing happened".
    has_progress = progress_status is not None and not rejected
    completed = has_progress and progress_status == "completed"
    not_accepted = has_progress and progress_status == "not_accepted"
    actual = float(actual_hours) if has_progress and actual_hours is not None else 0.0

    display_date = completion_date if (has_progress and completion_date) else _resolve_date(
        member_date, planned_date, anchor_date, calendar_month, week_slot,
    )

    if category == "attendance":
        if not has_progress or attendance_status is None:
            timestamp_display = ""
        elif attendance_status in {"attended", "makeup"}:
            timestamp_display = "attended"
        else:
            timestamp_display = "not attended"
    elif timestamp_from and timestamp_to:
        timestamp_display = f"{timestamp_from:%H:%M}–{timestamp_to:%H:%M}"
    elif actual > 0:
        timestamp_display = "input"
    else:
        timestamp_display = ""

    iframe_url = None
    if material_ref and material_ref.startswith("lms:"):
        # Catalog-resolved only — never auditor-typed (design invariant); the
        # Office-PDF unwrap keeps plan rows identical to mirror rows.
        iframe_url = activity_content_url(video_iframe_url, reading_iframe_url, reading_type)

    ksbs_payload = _ksbs_dict(ksbs)

    return {
        "activity_id": f"plan:{activity_key}",
        "source_activity_id": str(activity_key),
        "group_id": None,
        "group_name": group_name,
        "learner_id": int(aptem_id),
        "lms_learner_id": None,
        "learner_name": learner_name or f"Learner {aptem_id}",
        "date": display_date.isoformat() if display_date else None,
        # Fixed bucketing: the plan month, never the completion month.
        "month": calendar_month,
        "month_label": _month_label(calendar_month),
        "category": category,
        "activity": title,
        "activity_subtitle": subtitle or note,
        "planned": float(planned_hours) if planned_hours is not None else 0.0,
        "actual": actual,
        "mapped_seconds": int(round(actual * 3600)) if has_progress else None,
        # Plan rows are auditor-owned: their hours are always "mapped".
        "hours_mapped": True,
        "reporting_method": "Manual plan",
        "timestamp_from": timestamp_from.strftime("%H:%M:%S") if timestamp_from else None,
        "timestamp_to": timestamp_to.strftime("%H:%M:%S") if timestamp_to else None,
        "timestamp_display": timestamp_display,
        "status": progress_status or "planned",
        "completed": completed,
        "not_accepted": not_accepted,
        "video_started": None,
        "video_completed": None,
        "reading_viewed": bool(reading_viewed) if has_progress and reading_viewed is not None else None,
        "quiz_attempted": bool(quiz_attempted) if has_progress and quiz_attempted is not None else None,
        "quiz_passed": bool(quiz_passed) if has_progress and quiz_passed is not None else None,
        "quiz_score": None,
        "quiz_maximum_score": None,
        "has_reading": bool(reading_iframe_url or reading_text_body),
        "has_quiz": catalog_quiz_id is not None,
        "configured_duration_minutes": None,
        "ksbs": ksbs_payload,
        "iframe_url": iframe_url,
        "reporting_week_label": f"Week {week_slot}",
        "created_at": created_at.isoformat() if created_at else None,
        "source": "Manual_audit",
        "plan": {
            "activity_key": str(activity_key),
            "group_id": group_id,
            "group_name": group_name,
            "material_ref": material_ref,
            # Reading+Quiz bundles: the week's materials grouped in this one
            # row (one shared hours figure) — [{ref: 'lms:<id>', title}].
            "bundle": bundle_refs,
        },
    }


def plan_rows_for_learner(cursor, aptem_id, *, month="", category="", search=""):
    """All projected plan rows for one learner + the claims they make.

    Returns ``(rows, claims)`` where rows already honour the month/category/
    search filters, and claims cover EVERY plan row (unfiltered) so mirror
    suppression works in the all-months view too:
    ``claims = {"lms_ids": {int}, "sessions": {(module_slug, iso_date)}}``.
    """
    _ensure_ready(cursor)
    cursor.execute(_PLAN_ROWS_SQL, {"aptem_id": aptem_id})
    raw = cursor.fetchall()

    claims = {"lms_ids": set(), "sessions": set()}
    rows = []
    needle = (search or "").strip().lower()
    for record in raw:
        payload = _plan_row_payload(record, aptem_id)
        ref = payload["plan"]["material_ref"] or ""
        if ref.startswith("lms:"):
            try:
                claims["lms_ids"].add(int(ref[4:]))
            except ValueError:
                pass
        elif ref.startswith("session:"):
            parts = ref.split(":")
            if len(parts) == 3:
                claims["sessions"].add((parts[1], parts[2]))
        # A bundle claims every material it groups — their mirror rows are
        # superseded by this one shared-hours row.
        for entry in payload["plan"].get("bundle") or []:
            bundle_ref = str((entry or {}).get("ref") or "")
            if bundle_ref.startswith("lms:"):
                try:
                    claims["lms_ids"].add(int(bundle_ref[4:]))
                except ValueError:
                    pass
        if month and payload["month"] != month:
            continue
        if category and payload["category"].lower() != category.lower():
            continue
        if needle and needle not in payload["activity"].lower() and needle not in payload["activity_id"].lower():
            continue
        rows.append(payload)
    return rows, claims
