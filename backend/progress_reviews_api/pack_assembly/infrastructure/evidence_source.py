"""Evidence uploaded in the review window, with marking status and stable image references."""

from __future__ import annotations

import logging

from django.conf import settings
from django.db import DatabaseError
from progress_reviews_api.evidence_images import blob_image_ref
from progress_reviews_api.pack_assembly.domain.evidence_classes import (
    _classify_evidence,
    _normalize_training_plan_details,
)
from progress_reviews_api.pack_assembly.domain.pack_values import (
    NOT_AVAILABLE,
    _clean,
    _parse_date,
    _within,
)
from progress_reviews_api.period import ReviewPeriod

logger = logging.getLogger('progress_reviews_api.review_pack')


def _build_evidence_sections(kind, learner_id, period: ReviewPeriod, warnings: list):
    try:
        from learner_api.evidence import _marking_status, ensure_evidence_tables
        from learner_api.evidence_storage import azure_configured, get_download_sas
        from django.db import connections

        ensure_evidence_tables()
        with connections["enrolment"].cursor() as cur:
            from learner_api.evidence_ownership import profile_id_for_source
            learner_profile_id = profile_id_for_source(cur, kind, learner_id)
            if learner_profile_id is None:
                rows = []
            else:
                cur.execute(
                    'select evidence.id, evidence.original_filename, evidence.content_type, '
                    'evidence.size_bytes, evidence.status, evidence.scan_result, '
                    'evidence.section_ref, evidence.uploaded_at, evidence."Training_plan_details", '
                    'evidence.component_ref, evidence.progress_entry_id, evidence.blob_name, '
                    'evidence.plan_component_id, progress.component_type as progress_component_type, '
                    'component.type as curriculum_component_type, '
                    'component.workplace_evidence_required '
                    'from "Learner"."evidence_files" evidence '
                    'left join "Learner"."learner_progress_entries" progress '
                    '  on progress.id = evidence.progress_entry_id '
                    ' and progress.learner_id = evidence.learner_profile_id '
                    ' and progress.deleted_at is null '
                    'left join curriculum.components component on component.id = evidence.section_ref '
                    'where evidence.learner_kind = %s and evidence.learner_profile_id = %s '
                    'order by evidence.uploaded_at desc',
                    [kind, learner_profile_id],
                )
                columns = [c[0] for c in cur.description]
                rows = [dict(zip(columns, row)) for row in cur.fetchall()]
    except DatabaseError as exc:
        logger.warning("Progress review: evidence lookup failed for learner %s: %s", learner_id, exc)
        warnings.append("Evidence records could not be loaded; evidence section is empty.")
        return [], [], []
    except Exception as exc:  # ensure_evidence_tables/network
        logger.warning("Progress review: evidence lookup failed for learner %s: %s", learner_id, exc)
        warnings.append("Evidence records could not be loaded; evidence section is empty.")
        return [], [], []

    evidence_out = []
    for row in rows:
        uploaded_at = _parse_date(row.get("uploaded_at"))
        if not _within(uploaded_at, period.review_period_start, period.review_period_end):
            continue
        details = _normalize_training_plan_details(row.get("Training_plan_details"))
        ksb_codes = details.get("ksbCodes")
        try:
            marking = _marking_status(kind, learner_id, row.get("section_ref"))
        except Exception:
            marking = "unknown"
        file_link = NOT_AVAILABLE
        if row.get("status") == "approved" and azure_configured():
            try:
                file_link = get_download_sas(
                    settings.AZURE_APPROVED_CONTAINER, row["blob_name"],
                    filename=row["original_filename"],
                )
            except Exception:
                file_link = NOT_AVAILABLE

        item = {
            "evidence_title": row.get("original_filename") or NOT_AVAILABLE,
            "evidence_date": uploaded_at.isoformat() if uploaded_at else NOT_AVAILABLE,
            "evidence_type": row.get("content_type") or NOT_AVAILABLE,
            "evidence_status": row.get("status") or NOT_AVAILABLE,
            "evidence_summary": details.get("componentTitle") or NOT_AVAILABLE,
            "evidence_file_link": file_link,
            # A stable blob reference, not the short-lived SAS link, so a deck
            # rebuilt later from this snapshot (an edit) still finds the image.
            "image_or_screenshot_link": (
                blob_image_ref(settings.AZURE_APPROVED_CONTAINER, row["blob_name"])
                if row.get("status") == "approved" and _clean(row.get("content_type")).startswith("image/")
                else NOT_AVAILABLE
            ),
            "manager_verification_status": marking or "not submitted",
            "ai_classification_summary": NOT_AVAILABLE,
            "ksb_mappings": ksb_codes or [],
            "evidence_strength": "strong" if marking == "accepted" else ("pending" if row.get("status") == "pending" else "unverified"),
            "_kind": _classify_evidence({
                **row,
                "trainingPlanDetails": details,
                "sectionRef": row.get("section_ref"),
                "componentRef": row.get("component_ref"),
                "progressEntryId": row.get("progress_entry_id"),
                "planComponentId": row.get("plan_component_id"),
                "progressComponentType": row.get("progress_component_type"),
                "curriculumComponentType": row.get("curriculum_component_type"),
                "workplaceEvidenceRequired": row.get("workplace_evidence_required"),
            }),
        }
        evidence_out.append(item)

    if not evidence_out:
        warnings.append("No evidence was uploaded inside this review period.")

    assignments = [dict(item) for item in evidence_out if item["_kind"] == "assignment"]
    workplace = [dict(item) for item in evidence_out if item["_kind"] == "workplace_activity"]
    for item in evidence_out:
        item.pop("_kind", None)
    for item in assignments:
        item.pop("_kind", None)
    for item in workplace:
        item.pop("_kind", None)
    return evidence_out, assignments, workplace
