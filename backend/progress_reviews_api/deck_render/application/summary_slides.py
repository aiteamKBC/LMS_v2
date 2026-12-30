"""Title, snapshot, closure, attendance, progress/OTJ/LMS and EPA slides."""

from __future__ import annotations

from progress_reviews_api import slide_cloner as sc
from progress_reviews_api import text_fit as fit
from progress_reviews_api.deck_render.domain.slide_text import (
    _date_label,
    _hours,
    _month_range_label,
    _pct,
    _rag_label_and_tone,
    _s,
)
from progress_reviews_api.deck_render.infrastructure.shape_writes import (
    _set,
    _set_breadcrumb,
    _set_bullets,
    _set_in_group,
    _set_para,
    _set_stat,
    _shape_in_group,
    _shapes,
    _table,
)
from progress_reviews_api.review_pack import NOT_AVAILABLE


def _populate_title(slide, pack):
    learner, review = pack["learner"], pack["review"]
    shapes = _shapes(slide)
    _set(slide, 5, _s(learner.get("programme")))
    _set(slide, 7, _s(learner.get("full_name")))
    _set(slide, 8, f"Employer: {_s(learner.get('employer'))}")
    _set(slide, 9, f"Manager: {_s(learner.get('manager_name'))}")
    period_label = f"{_date_label(review.get('review_period_start'))} to {_date_label(review.get('review_period_end'))}"
    _set(slide, 10, f"Review period: {period_label}")


def _populate_snapshot(slide, pack):
    progress, otj, attendance, ksbs = pack["progress"], pack["otj"], pack["attendance"], pack["ksbs"]
    review = pack["review"]
    month_label = _month_range_label(review["review_period_start"], review["review_period_end"])

    headline = (
        f"Programme progress is {_pct(progress.get('current_programme_progress_percentage'))} "
        f"against a {_pct(progress.get('target_progress_percentage'))} target, "
        f"with {_s(otj.get('completed_otj_hours'))} OTJ hours completed."
    )
    _set(slide, 5, headline)

    _set_stat(slide, 8, _pct(attendance.get("attendance_percentage")))
    _set(slide, 9, f"Attendance across {month_label}")
    catch_ups_needed = attendance.get("catch_ups_needed")
    _set(slide, 10, "Catch-ups used where needed" if not catch_ups_needed else f"{catch_ups_needed} catch-up(s) still needed")

    _set_stat(slide, 13, _pct(progress.get("current_programme_progress_percentage")))
    _set(slide, 15, f"Target: {_pct(progress.get('target_progress_percentage'))}")

    _set_stat(slide, 18, _hours(otj.get("completed_otj_hours")))
    _set(slide, 20, f"Variance: {_hours(otj.get('variance'))}")

    ksb_progress_all = ksbs.get("knowledge_evidenced", []) + ksbs.get("skills_evidenced", []) + ksbs.get("behaviours_evidenced", [])
    module_pct = pack["lms_modules"][0]["completion_percentage"] if pack["lms_modules"] else None
    _set_stat(slide, 23, _pct(module_pct) if module_pct is not None else NOT_AVAILABLE)
    _set(slide, 24, "Key LMS module" if not pack["lms_modules"] else pack["lms_modules"][0]["module"])
    _set(slide, 25, "Keep clicking complete")

    rag_label, _tone = _rag_label_and_tone(otj.get("risk_status"))
    _set(slide, 28, rag_label)
    _set(slide, 29, _s(otj.get("risk_status")))

    coach_summary = [
        f"KSB coverage: {len(ksb_progress_all)} KSB(s) fully evidenced to date.",
        f"OTJ status: {_s(otj.get('risk_status'))}, forecast {_hours(otj.get('forecast_hours'))}.",
        f"Evidence this period: {len(pack['evidence'])} item(s) uploaded.",
    ]
    _set_bullets(slide, 31, coach_summary, header_count=1)

    focus = [f"{a['title']} — {a['detail']}" for a in pack["actions"]]
    _set_bullets(slide, 33, focus, header_count=1)

    learner_name = pack["learner"].get("full_name")
    if rag_label in ("Green",):
        judgement = f"Overall: {learner_name} is on track, with {_s(otj.get('risk_status')).lower()} OTJ progress."
    elif rag_label == NOT_AVAILABLE:
        judgement = f"Overall: {learner_name}'s progress this period is {NOT_AVAILABLE}."
    else:
        judgement = f"Overall: {learner_name} needs focused support this period — OTJ status is {_s(otj.get('risk_status')).lower()}."
    _set_in_group(slide, 35, 1, judgement)


def _populate_closure(slide, pack):
    """The one Curtis-sourced slide in the template — its shape order differs
    from every Bethanie-sourced slide (breadcrumb at index 2, not 3; the
    employer label and the closing action bar sit inside groups), mapped
    directly from the template inspection rather than reused indices."""
    review, progress, ksbs, learner = pack["review"], pack["progress"], pack["ksbs"], pack["learner"]
    _set_breadcrumb(slide, pack, index=2)

    priority_codes = ", ".join(item["code"] for item in ksbs.get("priority_next", [])[:4]) or NOT_AVAILABLE
    _set(slide, 4, f"The only overdue activity is this review. Once confirmed, focus moves to {progress.get('next_module')} and KSB evidence development.")

    _set(slide, 7, _date_label(review.get("review_date")))
    _set(slide, 8, f"Progress Review {_s(review.get('review_number'))}")
    _set(slide, 9, f"Complete today and confirm the review within 48 hours.")

    _set(slide, 12, _month_range_label(review.get("action_period_start"), review.get("action_period_end")))
    _set(slide, 13, "Live workplace evidence project")
    _set(slide, 14, (
        f"Agree one project by {_date_label(review.get('action_period_start'))}; "
        f"submit the verified pack by {_date_label(review.get('action_period_end'))}."
    ))

    evidence_needed = [
        f"Workplace evidence targeting {priority_codes}.",
        "Date, start time, finish time and actual OTJ hours.",
        "Concise notes and one example of workplace application.",
        "Reflection and relevant KSB mapping uploaded within 48 hours.",
    ]
    _set_bullets(slide, 16, evidence_needed, header_count=1, limit=4)
    _set_para(slide, 16, 0, "What will evidence each activity")

    protocol = [
        "Protect dedicated OTJ time each week.",
        "Record only genuine new learning; avoid duplicate OTJ claims.",
        "Retain drafts, screenshots and approval evidence.",
        "Raise access, release or workload barriers promptly.",
    ]
    _set_bullets(slide, 18, protocol, header_count=1, limit=4)

    practical_action = _shape_in_group(slide, 21, 1)
    if practical_action is not None:
        sc.set_all_text(practical_action, fit.clamp(
            f"Practical action: close review {review.get('review_number')} today; "
            f"agree the live evidence project by {_date_label(review.get('action_period_start'))}.",
            220,
        ))

    employer_label = _shape_in_group(slide, 22, 1)
    if employer_label is not None:
        sc.set_all_text(employer_label, _s(learner.get("employer")).upper())


def _populate_attendance(slide, pack):
    attendance, learner = pack["attendance"], pack["learner"]
    _set(slide, 5, (
        f"{learner.get('full_name')} recorded {_pct(attendance.get('attendance_percentage'))} attendance this period."
        if attendance.get("attendance_percentage") != NOT_AVAILABLE
        else f"Attendance data for {learner.get('full_name')} is {NOT_AVAILABLE} for this review window."
    ))
    monthly = attendance.get("monthly_summary") or []
    slots = [(8, 9, 10), (13, 14, 15), (18, 19, 20)]
    for i, (month_idx, pct_idx, note_idx) in enumerate(slots):
        if i < len(monthly):
            entry = monthly[i]
            _set(slide, month_idx, entry["month"].split()[0])
            rate = round(entry["present"] / entry["sessions"] * 100) if entry.get("sessions") else None
            _set(slide, pct_idx, f"Attendance: {_pct(rate)}")
            _set(slide, note_idx, "Engagement sustained" if entry.get("absent", 0) == 0 else "Catch-up approach used")
        else:
            _set_stat(slide, month_idx, NOT_AVAILABLE)
            _set(slide, pct_idx, NOT_AVAILABLE)
            _set(slide, note_idx, NOT_AVAILABLE)

    working_well = [attendance.get("engagement_notes") or NOT_AVAILABLE]
    _set_bullets(slide, 22, working_well, header_count=1)
    future_protocol = ["Any missed session should trigger a prompt catch-up, recorded the same week."]
    _set_bullets(slide, 24, future_protocol, header_count=1)

    practical_action = _shape_in_group(slide, 26, 1)
    if practical_action is not None:
        missed = attendance.get("missed_sessions")
        text = (
            f"Practical action: agree a catch-up plan for {missed} missed session(s)."
            if isinstance(missed, int) and missed > 0
            else "Practical action: no catch-up action needed this period."
        )
        sc.set_all_text(practical_action, fit.clamp(text, 160))


def _populate_progress_otj_lms(slide, pack):
    progress, otj = pack["progress"], pack["otj"]
    _set(slide, 5, (
        f"Programme progress and OTJ hours against target, with a clear action for the coming period."
    ))
    shapes = _shapes(slide)
    current_pct = progress.get("current_programme_progress_percentage")
    target_pct = progress.get("target_progress_percentage")
    _set(slide, 10, f"Current: {_pct(current_pct)}")
    _set_stat(slide, 11, _pct(current_pct))
    _set(slide, 14, f"Target: {_pct(target_pct)}")
    _set_stat(slide, 15, _pct(target_pct))
    if isinstance(current_pct, (int, float)):
        sc.set_proportional_fill_width(shapes[9], shapes[8], current_pct / 100)
    if isinstance(target_pct, (int, float)):
        sc.set_proportional_fill_width(shapes[13], shapes[12], target_pct / 100)
    rag_label, _tone = _rag_label_and_tone(otj.get("risk_status"))
    _set(slide, 16, f"{_s(pack['learner'].get('full_name'))} is {rag_label.lower()} with progress." if rag_label != NOT_AVAILABLE else NOT_AVAILABLE)

    _set_stat(slide, 21, _s(otj.get("completed_otj_hours")))
    _set_stat(slide, 25, _s(otj.get("variance")))
    _set(slide, 26, "Ahead of track" if isinstance(otj.get("variance"), (int, float)) and otj["variance"] >= 0 else "Behind target")
    _set(slide, 30, "Healthy pace" if rag_label == "Green" else rag_label)
    _set(slide, 31, _s(otj.get("duplicate_or_weak_otj_warning")))

    modules = pack["lms_modules"]
    module_slots = [(36, 35, 34), (39, 38, 37), (42, 41, 40)]
    for idx, (label_idx, fill_idx, track_idx) in enumerate(module_slots):
        if idx < len(modules):
            m = modules[idx]
            _set(slide, label_idx, f"{m['module']} {m['completion_percentage']}%")
            sc.set_proportional_fill_width(shapes[fill_idx], shapes[track_idx], m["completion_percentage"] / 100)
        else:
            _set(slide, label_idx, NOT_AVAILABLE)
            sc.set_proportional_fill_width(shapes[fill_idx], shapes[track_idx], 0)
    _set(slide, 43, f"• Action: {progress.get('action_notes')}")


def _populate_epa(slide, pack):
    epa = pack["epa"]
    _set(slide, 5, "Confidence across each EPA component, and the outstanding evidence admin that affects it.")
    _set(slide, 8, _s(epa.get("current_readiness")))
    _set(slide, 9, (epa.get("portfolio_risks") or [NOT_AVAILABLE])[0])
    _set(slide, 12, _s(pack["progress"].get("overdue_lms_activities")))
    _set(slide, 15, (epa.get("evidence_admin_risks") or [NOT_AVAILABLE])[0])

    table_shape = _table(slide)
    if table_shape:
        rows = [
            ("Multiple Choice Test", epa.get("multiple_choice_test_confidence")),
            ("Project Showcase", epa.get("project_showcase_confidence")),
            ("Professional Discussion", epa.get("professional_discussion_confidence")),
        ]
        for row_index, (area, confidence) in enumerate(rows, start=1):
            sc.set_table_cell(table_shape, row_index, 0, area)
            sc.set_table_cell(table_shape, row_index, 1, fit.clamp(confidence, 30))
            sc.set_table_cell(table_shape, row_index, 2, fit.clamp(confidence, 90))
