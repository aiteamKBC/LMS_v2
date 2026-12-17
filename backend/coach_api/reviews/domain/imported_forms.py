"""Reading answers out of imported (Aptem) review forms, and the version token of an adopted booking. Pure: no Django, DB or Graph."""

from coach_api.shared.domain.values import clean_text
import hashlib
import json


def _imported_review_field(field, *, section_id, index, historical=False):
    label = clean_text(field.get("label")) or f"Imported field {index + 1}"
    configuration = {"imported": True}
    description = clean_text(field.get("description"))
    if description:
        configuration["description"] = description
    if historical and field.get("preserveEmpty"):
        configuration["preserveEmpty"] = True
    historical_id = field.get("sourceFieldKey") if historical and field.get("historicalSupplement") else None
    field_index = index
    if historical:
        field_index = f"source:{historical_id}" if historical_id else field.get("historicalIndex", index)
    return {
        "id": f"aptem-field:{section_id}:{field_index}",
        "title": label,
        "fieldType": "title_description" if historical_id and field.get("fieldType") == "title_description" else "text_multiline",
        "required": False,
        "displayOrder": index,
        "configuration": configuration,
        "parentFieldId": None,
        "conditionValue": None,
        "answer": field.get("displayValue", field.get("value")) if historical else field.get("value"),
        "answeredBy": None,
        "answeredAt": None,
        "yesFields": [],
        "noFields": [],
    }


# Intended step order of an imported Aptem Monthly Coaching Meeting, matched
# by title prefix (casefolded). Aptem's exported ``section_order`` puts
# "Previous Meeting Summary" last and, for some records, runs the whole form
# backwards; the LMS MCM form (pages/shared/monthlyCoachingForm.ts and the
# seeded Curriculum template) opens with the previous meeting's summary and
# then walks the agenda. Sections not listed keep their Aptem relative order
# after the known ones.
_IMPORTED_MCM_SECTION_ORDER = (
    "learner information",
    "previous meeting summary",
    "opening the meeting",
    "learner presentation",
    "reflection on knowledge",
    "preparing for next month",
    "learning resources",
    "wellbeing",
    "learner feedback",
    "additional comments",
    "confirm next meeting",
    "meeting details",
    "meeting summary",
)


def _imported_mcm_section_rank(title: str) -> int | None:
    normalized = " ".join(clean_text(title).casefold().split())
    for rank, prefix in enumerate(_IMPORTED_MCM_SECTION_ORDER):
        if normalized.startswith(prefix):
            return rank
    return None


def _imported_progress_metric(*, actual, expected, planned, actual_percent, expected_percent):
    variance = (
        round(actual_percent - expected_percent, 2)
        if actual_percent is not None and expected_percent is not None
        else None
    )
    return {
        "actual": actual,
        "expected": expected,
        "planned": planned,
        "actualPercent": actual_percent,
        "expectedPercent": expected_percent,
        "variancePercent": variance,
        "varianceDirection": "above" if variance is not None and variance >= 0 else "below" if variance is not None else "",
    }


def _migrated_booking_adoption_version(overlay):
    """Draft basis that survives a status-only adoption (including a lost reply).

    Keep the ordinary answerVersion unchanged. A retry may advance that version
    only if answers, questions and other saved review work still match.
    """
    state = {name: getattr(overlay, name, None) for name in (
        "answers", "template_snapshot", "migrated_template_id", "progress_snapshot",
        "meeting_intelligence", "signature_requirements",
    )}
    return hashlib.sha256(json.dumps(state, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
