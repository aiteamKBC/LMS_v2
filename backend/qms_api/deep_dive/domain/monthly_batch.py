"""Monthly Deep Dive batch rules: postcode-area order, the 30-learner cap and the row copied from Created_users."""
import re

from qms_api.deep_dive.domain.record_fields import _text


def _postcode_area(postcode):
    """Use the leading letters of a UK postcode as its area (CT1 1AA → CT)."""
    match = re.fullmatch(r"\s*([A-Z]{1,2})[0-9][0-9A-Z]?\s+[0-9][A-Z]{2}\s*", _text(postcode, 32), re.I)
    return match.group(1).upper() if match else None


def _postcode_ordered_candidates(learners, existing_ids, postcodes):
    """Keep each postcode area together; unknown postcodes stay in the queue."""
    eligible = (learner for learner in learners if str(learner.id) not in existing_ids)

    def sort_key(learner):
        postcode = postcodes.get(learner.id)
        area = _postcode_area(postcode)
        return area is None, area or "", _text(postcode).upper(), learner.id

    return sorted(eligible, key=sort_key)


def _monthly_sync_selection(learners, existing_ids, monthly_ids, postcodes):
    slots = max(0, 30 - len(monthly_ids))
    pending = _postcode_ordered_candidates(learners, existing_ids, postcodes)
    return pending[:slots], max(0, len(pending) - slots), slots


def _created_user_values(user):
    full_name = _text(getattr(user, "username", ""), 511)
    parts = full_name.split()
    first_name = parts[0] if parts else ""
    surname = " ".join(parts[1:]) if len(parts) > 1 else ""
    return {
        "identity_key": f"lms:{user.id}",
        "source_file_name": "LMS Created_users monthly sync",
        "source_file_hash": "",
        "source_sheet": "Created_users",
        "source_row": user.id,
        "lms_learner_id": user.id,
        "first_name": first_name,
        "surname": surname,
        "full_name": full_name or f"Learner {user.id}",
        "date_of_birth": _text(getattr(user, "date_of_birth", ""), 32),
        "uln": "",
        "qualification": "",
        "level": "",
        "start_date": _text(getattr(user, "learner_start_date", "") or getattr(user, "start_date", ""), 32),
        "practical_end_date": _text(getattr(user, "practical_period_end_date", "") or getattr(user, "end_date", ""), 32),
        "apprenticeship_end_date": _text(getattr(user, "apprenticeship_end_date", ""), 32),
        "planned_gateway_date": "",
        "planned_epa_date": "",
        "raw": {
            "source": "enrolment.Created_users",
            "learnerType": _text(getattr(user, "learner_type", ""), 64),
            "email": _text(getattr(user, "email", "")),
            "reference": _text(getattr(user, "reference_number", "")),
            "programme": _text(getattr(user, "programme", "")),
            "cohort": _text(getattr(user, "cohort", "")),
        },
    }
