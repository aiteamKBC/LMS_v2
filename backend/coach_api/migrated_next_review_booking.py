"""Add next-meeting confirmation to active migrated review templates."""

from copy import deepcopy


QUESTION = "Please confirm that the next session has been booked through the coaching booking system."
SECTION_TITLE = "Confirm Next Meeting & Close (5 minutes)"
SECTION_KEY = "lms-next-meeting-close"
FIELD_KEY = "lms-next-meeting-booked"
REASON_KEY = "lms-next-meeting-delay-reason"
FAMILIES = {"MCM", "PR", "PR_SKILLS_RADAR"}


def _reason_child(field):
    return next((child for child in field.get("ifFalse") or []
                 if child.get("key") == REASON_KEY or child.get("title", "").strip().casefold() == "why?"), None)


def _all_fields(definition):
    def walk(field):
        yield field
        for branch in ("ifTrue", "ifFalse"):
            for child in field.get(branch) or []:
                yield from walk(child)

    for section in definition["sections"]:
        for field in section["fields"]:
            yield from walk(field)


def with_next_review_booking(definition, family):
    """Return (action, copy); never alter the supplied template or saved answers."""
    if family not in FAMILIES:
        raise ValueError("Next-meeting booking applies to MCM and Progress Review templates only.")
    updated = deepcopy(definition)
    matches = [field for field in _all_fields(updated) if field.get("title", "").strip().casefold() == QUESTION.casefold()]
    if len(matches) > 1:
        raise ValueError("The template contains more than one next-meeting confirmation question.")
    if matches:
        field = matches[0]
        if field.get("aptemType") not in (2, 6):
            raise ValueError("The existing next-meeting question must be Yes/No.")
        roles = field.get("respondentRoles") or []
        access_added = "participant" not in roles
        if access_added:
            field["respondentRoles"] = [*roles, "participant"]
        reason = _reason_child(field)
        if reason and reason.get("mandatory") and "participant" in (reason.get("respondentRoles") or []):
            return ("add_learner_access" if access_added else "already_present"), updated
        field["aptemType"] = 6
        field.setdefault("ifTrue", [])
        if reason:
            reason["mandatory"] = True
            reason["respondentRoles"] = list(dict.fromkeys([*(reason.get("respondentRoles") or []), "participant"]))
        else:
            if any(item.get("key") == REASON_KEY for item in _all_fields(updated)):
                raise ValueError("The next-meeting delay reason key is already used by another question.")
            field["ifFalse"] = [*(field.get("ifFalse") or []), {
                "key": REASON_KEY, "title": "Why?", "aptemType": 13,
                "order": len(field.get("ifFalse") or []), "mandatory": True,
                "respondentRoles": ["participant"],
            }]
        return ("add_learner_access_and_reason" if access_added else "add_reason"), updated
    if family == "MCM":
        raise ValueError("An active MCM template has no next-meeting question to grant learner access to.")

    if any(section["key"] == SECTION_KEY for section in updated["sections"]):
        raise ValueError("The next-meeting section key is already used by another section.")
    if any(field["key"] == FIELD_KEY for field in _all_fields(updated)):
        raise ValueError("The next-meeting field key is already used by another question.")
    next_order = max(section.get("order", 0) for section in updated["sections"]) + 1
    updated["sections"].append({
        "key": SECTION_KEY,
        "title": SECTION_TITLE,
        "order": next_order,
        "fields": [{
            "key": FIELD_KEY,
            "title": QUESTION,
            "aptemType": 6,
            "order": 0,
            "mandatory": True,
            "respondentRoles": ["participant"],
            "ifTrue": [],
            "ifFalse": [{
                "key": REASON_KEY, "title": "Why?", "aptemType": 13,
                "order": 0, "mandatory": True, "respondentRoles": ["participant"],
            }],
        }],
    })
    return "add_question", updated
