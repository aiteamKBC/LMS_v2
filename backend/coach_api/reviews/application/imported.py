"""Imported (Aptem) review forms and progress snapshots."""

from coach_api.reviews.domain.imported_forms import _imported_progress_metric
from coach_api.shared.domain.values import clean_text
from datetime import datetime
import json
import re


def _imported_review_has_usable_form(review: dict, *, has_normalized_sections: bool = False) -> bool:
    """Return whether an import contains a real form rather than metadata only."""
    if has_normalized_sections:
        return True
    return any(
        bool(section.get("fields") or section.get("tables") or clean_text(section.get("rawText")))
        for section in review.get("sections") or []
        if isinstance(section, dict)
    )


def _imported_progress_date(text: str, label: str) -> str | None:
    match = re.search(rf"{re.escape(label)}\s*:?\s*(\d{{1,2}}\s+[A-Za-z]{{3,9}}\s+\d{{4}})", text, re.IGNORECASE)
    if not match:
        return None
    for date_format in ("%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(match.group(1), date_format).date().isoformat()
        except ValueError:
            continue
    return None


def _imported_progress_snapshot_from_review(review: dict) -> dict | None:
    """Translate Aptem's historical Learning Progress sentence into the
    canonical visual snapshot contract without replacing it with live data.
    """
    progress_sections = [
        section for section in review.get("sections") or []
        if isinstance(section, dict) and clean_text(section.get("name")).casefold() == "learning progress"
    ]
    text = " ".join(clean_text(section.get("rawText")) for section in progress_sections).strip()
    # Aptem exports typographic dashes and non-breaking spaces in otherwise
    # identical labels (for example ``Off–The–Job``).  Normalise presentation
    # characters before matching; the original imported answer remains
    # untouched in the review form.
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", text)
    text = re.sub(r"\s+", " ", text.replace("\u00a0", " ")).strip()
    activities = re.search(
        r"Learning Plan Activities\s+(\d+)\s+of\s+(\d+)\s+Completed",
        text,
        re.IGNORECASE,
    )
    hours = re.search(
        r"Off[-\s]*The[-\s]*Job Hours Overall Progress\s+(\d+(?:\.\d+)?)%\s*\((\d+(?:\.\d+)?)h\).*?Planned Hours \(ILR\)\s+(\d+(?:\.\d+)?)h",
        text,
        re.IGNORECASE,
    )
    if not activities or not hours:
        return None

    completed_activities = int(activities.group(1))
    planned_activities = int(activities.group(2))
    target_values = re.search(
        r"Submitted Remaining Target\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)",
        text,
        re.IGNORECASE,
    )
    target_activities = int(target_values.group(4)) if target_values else None
    programme_actual_percent = round(completed_activities / planned_activities * 100, 2) if planned_activities else None
    programme_expected_percent = (
        round(target_activities / planned_activities * 100, 2)
        if planned_activities and target_activities is not None
        else None
    )
    completed_hours = float(hours.group(2))
    planned_hours = float(hours.group(3))
    hours_actual_percent = float(hours.group(1))
    calculated_from = _imported_progress_date(text, "Timeline Start")
    calculated_at = review.get("completedDate") or review.get("plannedDate")
    return {
        "calculationMethod": "aptem_imported_text",
        "schemaVersion": 1,
        "formulaVersion": "aptem_imported_text_v1",
        "calculatedFrom": calculated_from or calculated_at or "",
        "calculatedAt": calculated_at or calculated_from or "",
        "calculatedBy": "Aptem import",
        "weeksElapsed": None,
        "programmeProgress": _imported_progress_metric(
            actual=completed_activities,
            expected=target_activities,
            planned=planned_activities,
            actual_percent=programme_actual_percent,
            expected_percent=programme_expected_percent,
        ),
        "offTheJobHours": _imported_progress_metric(
            actual=completed_hours,
            expected=None,
            planned=planned_hours,
            actual_percent=hours_actual_percent,
            expected_percent=None,
        ),
        "ksbProgress": {
            "available": False,
            "title": "Apprenticeship Standard progress",
            "reason": "KSB progress was not available in this Aptem import.",
            "actualPercent": None,
            "expectedPercent": None,
        },
    }


def _imported_review_progress_snapshot(learner, review: dict, *, calculated_by: str):
    """Historical Aptem text only; opening any review must never calculate live."""
    return _imported_progress_snapshot_from_review(review)


def _validated_imported_review_planning(overlay, payload, owner_email, *, completing):
    """Validate optional draft planning against the verified prior Aptem review."""
    from coach_api.migrated_review_planning import planning_fields, stored_planning, validate_planning
    family = (overlay.template_snapshot.get('templateSource') or {}).get('family')
    if not planning_fields(overlay.template_snapshot.get('sections'), family):
        if 'reviewPlanning' in payload:
            raise ValueError('This review template has no target planning section.')
        return None
    value = payload.get('reviewPlanning')
    if value is None:
        saved = stored_planning(overlay)
        if not completing or not saved:
            if completing:
                raise ValueError('Add a target with focus, expected evidence and target month before submitting this review.')
            return None
        value = {'targets': saved.get('targets'), 'previousOutcomes': {
            'previousInstanceId': (saved.get('previous') or {}).get('previousInstanceId'),
            'statuses': (saved.get('previous') or {}).get('statuses', {}),
        }}
    from coach_api.reviews.application.migrated_previous import previous_review
    previous_response = previous_review(owner_email, overlay.event_key, profile_id=overlay.learner_profile_id)
    if previous_response.status_code != 200:
        raise ValueError('The previous review could not be verified. Reload before saving targets.')
    previous = json.loads(previous_response.content)
    previous_id = previous['instance']['id'] if previous.get('available') and previous.get('instance') else None
    return validate_planning(value, family=family, previous_id=previous_id,
                             previous_targets=previous.get('planningTargets') or [], completing=completing)
