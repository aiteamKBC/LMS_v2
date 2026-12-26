"""Deep Dive editable fields and the cleaning rules for Quality edits (operational and BIL overrides)."""
import re


EDITABLE_FIELDS = frozenset({
    "firstName", "surname", "fullName", "dateOfBirth", "uln", "qualification", "level",
    "startDate", "practicalEndDate", "apprenticeshipEndDate", "plannedGatewayDate", "plannedEpaDate",
    "observer", "reviewedBy", "notes",
})
OPERATIONAL_GROUP_FIELDS = {
    "mcm": {"last", "next", "lastCompleted", "dates"},
    "pr": {"last", "next", "lastCompleted", "dates"},
    "progress": {
        "otjhPlanned", "otjhExpected", "otjhActual", "expectedProgression", "actualProgression",
        "progressVariance", "progressHours", "riskRating", "otjhStatus", "ksbTarget", "ksbCompleted",
        "ksbStatus", "disability",
    },
    "inclusion": {
        "lldd", "llddCategories", "demographicsMatched", "otjStatus", "otjCompleted", "otjExpected",
        "ksbCompleted", "ksbTarget", "latestMonthly", "latestReview",
    },
    "plr": {"records"},
}
FIELD_MAP = {
    "firstName": "first_name", "surname": "surname", "fullName": "full_name", "dateOfBirth": "date_of_birth",
    "uln": "uln", "qualification": "qualification", "level": "level", "startDate": "start_date",
    "practicalEndDate": "practical_end_date", "apprenticeshipEndDate": "apprenticeship_end_date",
    "plannedGatewayDate": "planned_gateway_date", "plannedEpaDate": "planned_epa_date",
    "observer": "observer", "reviewedBy": "reviewed_by", "notes": "notes",
}


def _text(value, limit=255):
    return str(value or "").strip()[:limit]


def _metric_text(value):
    """Stringify reporting values without dropping a real numeric zero."""
    return "" if value is None else str(value).strip()


def _operational_overrides(value):
    if not isinstance(value, dict):
        raise ValueError("Operational details must be an object.")
    cleaned = {}
    for group, fields in OPERATIONAL_GROUP_FIELDS.items():
        section = value.get(group)
        if section is None:
            continue
        if not isinstance(section, dict):
            raise ValueError("Operational detail sections must be objects.")
        output = {}
        for key in fields:
            if key not in section:
                continue
            item = section[key]
            if group in {"mcm", "pr"} and key == "dates":
                if not isinstance(item, list) or len(item) > 50:
                    raise ValueError("Review dates must be a list of no more than 50 items.")
                dates = []
                for date_item in item:
                    if not isinstance(date_item, dict):
                        raise ValueError("Review date items must be objects.")
                    try:
                        number = int(date_item.get("number", len(dates) + 1))
                    except (TypeError, ValueError):
                        raise ValueError("Review date numbers must be integers.") from None
                    dates.append({
                        "number": max(1, min(number, 999)),
                        "date": _text(date_item.get("date"), 255),
                        "status": _text(date_item.get("status"), 255),
                    })
                output[key] = dates
            elif group == "inclusion" and key == "llddCategories":
                if not isinstance(item, list) or len(item) > 50:
                    raise ValueError("Support categories must be a list of no more than 50 items.")
                output[key] = [_text(entry, 255) for entry in item[:50] if _text(entry, 255)]
            elif group == "inclusion" and key == "demographicsMatched":
                output[key] = item if isinstance(item, bool) else None
            elif group == "plr" and key == "records":
                try:
                    output[key] = max(0, min(int(item), 100000))
                except (TypeError, ValueError):
                    raise ValueError("PLR records must be a non-negative number.") from None
            else:
                output[key] = _text(item, 255)
        if output:
            cleaned[group] = output
    return cleaned


def _merged_operational(authoritative, overrides):
    operational = dict((authoritative or {}).get("operational") or {})
    for group, section in (overrides or {}).items():
        if isinstance(section, dict) and isinstance(operational.get(group), dict):
            operational[group] = {**operational[group], **section}
        else:
            operational[group] = section
    return operational


def _bil_overrides(existing, value):
    """Change only the Quality BIL decision; None restores the Aptem value."""
    if value is not None and not isinstance(value, bool):
        raise ValueError("BIL record must be Yes, No, or use the Aptem value.")
    overrides = dict(existing or {})
    compliance = dict(overrides.get("compliance") or {})
    if value is None:
        compliance.pop("bilRecord", None)
    else:
        compliance["bilRecord"] = value
    if compliance:
        overrides["compliance"] = compliance
    else:
        overrides.pop("compliance", None)
    return overrides


def _normal(value):
    return re.sub(r"[^a-z0-9]", "", _text(value).casefold())


def _raw_text(raw, *keys):
    if not isinstance(raw, dict):
        return ""
    for key in keys:
        value = raw.get(key)
        if value not in (None, ""):
            return _text(value)
    return ""
