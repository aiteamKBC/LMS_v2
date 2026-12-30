"""SMART targets, professional responsibilities and manager question slides."""

from __future__ import annotations

from progress_reviews_api import slide_cloner as sc
from progress_reviews_api import text_fit as fit
from progress_reviews_api.deck_render.domain.slide_text import _date_label, _month_range_label
from progress_reviews_api.deck_render.infrastructure.shape_writes import (
    _set,
    _set_breadcrumb,
    _set_bullets,
    _set_para,
    _shape_in_group,
)
from progress_reviews_api.review_pack import NOT_AVAILABLE


def _populate_smart_targets(slide, pack):
    """Title/subheading/breadcrumb sit at indices 3/4/5 on this slide — the
    reverse of every earlier content slide (see the module docstring)."""
    review, actions = pack["review"], pack["actions"]
    _set(slide, 3, f"SMART Targets & Action Plan: {_month_range_label(review['action_period_start'], review['action_period_end'])}")
    _set(slide, 4, "Turn this review into measurable next steps, agreed and dated within the action period.")
    _set_breadcrumb(slide, pack, index=5)

    learner_name, manager_name = pack["learner"].get("full_name"), pack["learner"].get("manager_name")
    priority_codes = ", ".join(i["code"] for i in pack["ksbs"].get("priority_next", [])[:2]) or NOT_AVAILABLE
    focus_lines = [f"{i + 1}. {a['title']}: {a['detail']}" for i, a in enumerate(actions[:4])]
    _set_bullets(slide, 8, focus_lines, header_count=1, limit=4, prefix="")
    _set_bullets(slide, 9, [f"Treat KSB gaps ({priority_codes}) as evidence-building opportunities from live work."], header_count=1)

    # Shapes 12 and 15 hold a learner/manager-specific header as their own
    # first paragraph (not a reusable label like "Focus areas" above), so it
    # must be replaced too, not preserved as a header_count=1 template.
    for_learner_header = f"For {learner_name} and {manager_name}" if manager_name != NOT_AVAILABLE else f"For {learner_name}"
    for_learner = [f"Owner: {a['owner']} — due {_date_label(a['due_by'])}" for a in actions]
    _set_bullets(slide, 12, for_learner, header_count=1)
    _set_para(slide, 12, 0, for_learner_header)

    evidence_to_upload = ["Project brief or plan", "Manager verification", "Reflection mapped to KSBs"]
    _set_bullets(slide, 15, evidence_to_upload, header_count=1)
    _set_para(slide, 15, 0, f"Evidence {learner_name} can upload")

    decision_bar = _shape_in_group(slide, 16, 1)
    if decision_bar is not None:
        sc.set_all_text(decision_bar, fit.clamp(
            f"Decision today: agree {pack['learner'].get('full_name')}'s next evidence project, owner and dates.", 200,
        ))


def _populate_professional_responsibilities(slide, pack):
    """Title/subheading/breadcrumb at indices 3/4/5 — see _populate_smart_targets."""
    employer = pack["learner"].get("employer")
    _set(slide, 4, f"A short reminder before closing: safeguarding, British Values and what EPA evidence quality looks like at {employer}.")
    _set_breadcrumb(slide, pack, index=5)

    _set_bullets(slide, 8, [f"Protect everyone's right to learn and work safely at {employer}, free from harassment or discrimination."], header_count=1)
    _set_bullets(slide, 11, ["Democracy: encourage voice, challenge and feedback in every review."], header_count=1)
    _set_bullets(slide, 14, [
        "Multiple Choice Test: 50 questions, 90 minutes.",
        "Project Showcase and Professional Discussion draw directly on this portfolio.",
    ], header_count=1, limit=4)

    tip = _shape_in_group(slide, 15, 1)
    if tip is not None:
        sc.set_all_text(tip, fit.clamp(
            f"Keep it practical: every strong EPA example should show context, {pack['learner'].get('full_name')}'s action, and the outcome.", 200,
        ))


def _populate_manager_questions(slide, pack):
    """Title/breadcrumb at indices 3/5 — see _populate_smart_targets. Index 4
    (subheading) already carries the manager-feedback sentence."""
    review = pack["review"]
    manager = pack["learner"].get("manager_name")
    _set(slide, 4, f"{manager}'s feedback will help measure programme impact, confidence and EPA readiness." if manager != NOT_AVAILABLE else NOT_AVAILABLE)
    _set_breadcrumb(slide, pack, index=5)

    questions_header = _shape_in_group(slide, 7, 1)
    if questions_header is not None:
        sc.set_all_text(questions_header, fit.clamp(f"Questions for {manager}" if manager != NOT_AVAILABLE else "Questions for the line manager", 60))

    # These three text boxes have no internal header paragraph of their own
    # (their header is the separate pill-shaped label handled above) — every
    # paragraph is real content, so header_count=0 here, unlike the
    # header-plus-bullets shapes on the other slides.
    questions = [f"{i + 1}. {q}" for i, q in enumerate(pack["manager_questions"])]
    _set_bullets(slide, 8, questions, header_count=0, limit=8, prefix="")
    _set_bullets(slide, 11, ["Impact observed:", "Improvements noticed:", "Support agreed:"], header_count=0, prefix="")
    priority_codes = ", ".join(i["code"] for i in pack["ksbs"].get("priority_next", [])[:3]) or NOT_AVAILABLE
    _set_bullets(slide, 14, [
        f"Project / activity: agree evidence for {priority_codes}",
        f"{pack['learner'].get('full_name')}'s role:",
        "Evidence to upload:",
        f"Review date: {_date_label(review.get('action_period_end'))}",
    ], header_count=0, prefix="")

    closing = _shape_in_group(slide, 15, 1)
    if closing is not None:
        sc.set_all_text(closing, fit.clamp(
            f"Q/A: agree the next workplace learning opportunity and the evidence {pack['learner'].get('full_name')} will submit.", 200,
        ))
