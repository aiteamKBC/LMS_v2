"""Evidence classification: training-plan details and assignment / workplace / learning activity kinds."""

from __future__ import annotations

import json

from progress_reviews_api.pack_assembly.domain.pack_values import _clean


def _normalize_training_plan_details(value) -> dict:
    """"Learner"."evidence_files"."Training_plan_details" is a `json` column,
    which some rows hold as an already-decoded dict and others as a raw JSON
    string (older rows, or a driver that doesn't auto-decode plain `json`
    columns the way it does `jsonb`) — never assume which you got."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            decoded = json.loads(value)
        except ValueError:
            return {}
        return decoded if isinstance(decoded, dict) else {}
    return {}


def _classify_evidence(row: dict) -> str:
    """Classify from activity semantics, never from link existence alone.

    ``learning_activity`` is intentionally internal: those rows remain in the
    flat ``evidence`` response but do not claim to be assignments or workplace
    activity. Standalone library uploads retain the historical workplace
    treatment, as do explicit Extra Activity and workplace/project evidence.
    """
    details = row.get("trainingPlanDetails") or {}
    text = " ".join(str(v) for v in details.values() if isinstance(v, str)).lower()
    # The linked Progress Entry is authoritative. Curriculum metadata and the
    # historical upload payload are fallbacks for standalone/older rows only.
    component_type = next((
        _clean(value).lower().replace("-", "_").replace(" ", "_")
        for value in (
            row.get("progressComponentType"),
            row.get("curriculumComponentType"),
            details.get("componentType"),
        )
        if _clean(value)
    ), "")
    section_ref = _clean(row.get("sectionRef") or row.get("section_ref")).lower()
    if (
        section_ref.startswith("extra:")
        or component_type == "extra_activity"
        or row.get("workplaceEvidenceRequired") is True
        or "workplace" in text
        or "project" in text
    ):
        return "workplace_activity"
    if component_type == "assignment":
        return "assignment"
    if component_type or row.get("componentRef") or row.get("progressEntryId") or row.get("planComponentId"):
        return "learning_activity"
    return "workplace_activity"
