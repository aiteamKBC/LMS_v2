"""Assemble one learner's progress review pack from a validated canonical identity."""

from __future__ import annotations

import logging

from django.db import DatabaseError
from progress_reviews_api.identity import LearnerIdentityError
from progress_reviews_api.pack_assembly.domain.ksb_sections import (
    _build_epa_section,
    _build_ksb_sections,
)
from progress_reviews_api.pack_assembly.domain.learner_sections import (
    _build_learner_section,
    _build_otj_section,
    _build_progress_section,
    _build_review_section,
)
from progress_reviews_api.pack_assembly.domain.next_steps import (
    _build_actions,
    _build_manager_questions,
)
from progress_reviews_api.pack_assembly.infrastructure.attendance_source import (
    _build_attendance_section,
)
from progress_reviews_api.pack_assembly.infrastructure.evidence_source import (
    _build_evidence_sections,
)
from progress_reviews_api.period import ReviewPeriod

logger = logging.getLogger('progress_reviews_api.review_pack')


def build_review_pack(
    learner_identity,
    period: ReviewPeriod,
    *,
    review_id=None,
    generated_by="",
) -> dict:
    """Assemble a pack from one already validated canonical learner identity.

    Legacy source reads use the identity's explicit enrolment relationship.
    Everything else degrades to NOT_AVAILABLE plus a source_warnings entry.
    """
    from django.utils import timezone
    from learner_api.learner_detail import build_learner_detail

    warnings: list = []
    kind = learner_identity.learner_kind
    source = learner_identity.source
    profile = learner_identity.profile
    learner_id = learner_identity.enrolment_id

    try:
        detail = build_learner_detail(source, learner_id)
    except DatabaseError as exc:
        logger.warning("Progress review: build_learner_detail failed for learner %s: %s", learner_id, exc)
        warnings.append("Learner detail could not be loaded; programme/KSB/module sections are limited.")
        detail = {}

    # build_learner_detail refreshes the profile's OTJ snapshot. Preserve the
    # historical fresh read, but keep the validated identity relationship exact.
    profile.refresh_from_db()
    if int(profile.enrolment_id) != learner_identity.enrolment_id:
        raise LearnerIdentityError("Learner identity relationship changed while building the review.")

    try:
        from learner_api.dashboard_metrics import read_metrics

        metrics = read_metrics(source, kind)
    except Exception as exc:
        logger.warning("Progress review: learner metrics failed for learner %s: %s", learner_id, exc)
        warnings.append("Live learner metrics could not be read; current completed OTJ hours are unavailable.")
        metrics = None

    learner_section = _build_learner_section(source, profile, detail, warnings)
    review_section = _build_review_section(
        period, review_id=review_id, generated_by=generated_by, generated_at=timezone.now(),
    )
    attendance_section = _build_attendance_section(source, period, warnings)
    progress_section, lms_modules = _build_progress_section(detail, source, profile, metrics, period, warnings)
    otj_section = _build_otj_section(source, profile, detail, metrics, warnings)
    evidence, assignments, workplace_activities = _build_evidence_sections(kind, learner_id, period, warnings)
    ksb_sections, ksb_progress = _build_ksb_sections(detail, profile, warnings)
    epa_section = _build_epa_section(detail, ksb_progress, evidence, warnings)
    actions = _build_actions(period, progress_section, otj_section, ksb_sections["priority_next"])
    manager_questions, _manager = _build_manager_questions(learner_section["manager_name"])

    return {
        "learner": learner_section,
        "review": review_section,
        "attendance": attendance_section,
        "progress": progress_section,
        "otj": otj_section,
        "lms_modules": lms_modules,
        "evidence": evidence,
        "assignments": assignments,
        "workplace_activities": workplace_activities,
        "ksbs": ksb_sections,
        "epa": epa_section,
        "actions": actions,
        "manager_questions": manager_questions,
        "source_warnings": warnings,
    }
