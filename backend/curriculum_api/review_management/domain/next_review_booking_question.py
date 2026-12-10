"""Pure template definition and idempotent update for next-review booking."""
from copy import deepcopy


QUESTION = "Please confirm that the next session has been booked through the coaching booking system."
SEMANTIC_KEY = "next_review_booking_confirmation"
REASON_SEMANTIC_KEY = "next_review_booking_delay_reason"


def _reason_field():
    return {
        "id": "", "title": "Why?", "fieldType": "text_multiline", "required": True,
        "configuration": {"semanticKey": REASON_SEMANTIC_KEY, "respondentRoles": ["participant"]},
    }


PR_SECTIONS = [{
    "title": "Confirm Next Meeting & Close (5 minutes)",
    "estimatedMinutes": 5,
    "fields": [{
        "id": "",
        "title": QUESTION,
        "fieldType": "boolean_case_block",
        "required": True,
        "configuration": {"semanticKey": SEMANTIC_KEY, "respondentRoles": ["participant"]},
        "yesFields": [], "noFields": [_reason_field()],
    }],
}]


def _matching_fields(sections):
    return [field for section in sections for field in section.get("fields", [])
            if field.get("title", "").strip().casefold() == QUESTION.casefold()
            or (field.get("configuration") or {}).get("semanticKey") == SEMANTIC_KEY]


def _has_reason(field):
    return any((child.get("title", "").strip().casefold() == "why?"
               or (child.get("configuration") or {}).get("semanticKey") == REASON_SEMANTIC_KEY)
               and child.get("required")
               and "participant" in ((child.get("configuration") or {}).get("respondentRoles") or [])
               for child in field.get("noFields") or [])


def _has_required_flat_date(sections, field):
    return any(field in section.get("fields", []) and any(
        sibling.get("fieldType") == "date" and sibling.get("required")
        and sibling.get("title", "").strip().casefold() == "the date for the next coaching session is"
        for sibling in section["fields"]) for section in sections)


def plan_sections(sections):
    matches = _matching_fields(sections)
    if not matches:
        return "add"
    if len(matches) == 1 and matches[0].get("fieldType") in {"boolean", "boolean_case_block"}:
        roles = (matches[0].get("configuration") or {}).get("respondentRoles") or []
        if "participant" not in roles:
            return "add_participant"
        return "already_present" if _has_reason(matches[0]) else "add_reason"
    return "conflict"


def with_next_booking_question(sections):
    updated = deepcopy(sections)
    action = plan_sections(updated)
    if action == "add_participant":
        return with_next_booking_reason(with_mcm_participant_access(updated))
    if action == "add_reason":
        return with_next_booking_reason(updated)
    if action != "add":
        return updated
    matching_sections = [section for section in updated
                         if section.get("title", "").strip().casefold() == PR_SECTIONS[0]["title"].casefold()]
    # Existing editable reviews may already be in progress. Their new prompt
    # stays optional; newly seeded templates use the required default above.
    field = deepcopy(PR_SECTIONS[0]["fields"][0])
    field["required"] = False
    if len(matching_sections) == 1:
        matching_sections[0].setdefault("fields", []).append(field)
    else:
        section = deepcopy(PR_SECTIONS[0])
        section["fields"] = [field]
        updated.append(section)
    return updated


def plan_mcm_participant_access(sections):
    matches = _matching_fields(sections)
    if not matches:
        return "question_absent"
    if len(matches) != 1 or matches[0].get("fieldType") not in {"boolean", "boolean_case_block"}:
        return "conflict"
    roles = (matches[0].get("configuration") or {}).get("respondentRoles") or []
    if "participant" not in roles:
        return "add_participant"
    return "already_present" if _has_reason(matches[0]) and not _has_required_flat_date(sections, matches[0]) else "add_reason"


def with_mcm_participant_access(sections):
    updated = deepcopy(sections)
    if plan_mcm_participant_access(updated) != "add_participant":
        return updated
    field = _matching_fields(updated)[0]
    config = field.setdefault("configuration", {})
    config["respondentRoles"] = list(dict.fromkeys([*(config.get("respondentRoles") or []), "participant"]))
    config.setdefault("semanticKey", SEMANTIC_KEY)
    return updated


def with_next_booking_reason(sections):
    """Keep the existing confirmation ID and saved answers while adding the No reason."""
    updated = deepcopy(sections)
    matches = _matching_fields(updated)
    if len(matches) != 1 or matches[0].get("fieldType") not in {"boolean", "boolean_case_block"}:
        return updated
    field = matches[0]
    field["fieldType"] = "boolean_case_block"
    field["yesFields"] = field.get("yesFields") or []
    if not _has_reason(field):
        existing = next((child for child in field.get("noFields") or []
                         if child.get("title", "").strip().casefold() == "why?"
                         or (child.get("configuration") or {}).get("semanticKey") == REASON_SEMANTIC_KEY), None)
        if existing:
            existing["required"] = True
            configuration = existing.setdefault("configuration", {})
            configuration["respondentRoles"] = list(dict.fromkeys(
                [*(configuration.get("respondentRoles") or []), "participant"]))
        else:
            field["noFields"] = [*(field.get("noFields") or []), _reason_field()]
    # Older seeded MCMs kept a flat required date. No booking must be a valid
    # explained outcome, so the date is required only when nested under Yes.
    for section in updated:
        if field not in section.get("fields", []):
            continue
        for sibling in section["fields"]:
            if sibling.get("fieldType") == "date" and sibling.get("title", "").strip().casefold() == "the date for the next coaching session is":
                sibling["required"] = False
        break
    return updated
