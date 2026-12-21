"""Coach read-model visibility for learners who left their programme."""

import re


def is_withdrawn_programme_status(value):
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower()) == "withdrawn"


def visible_coach_profiles(profiles):
    return [profile for profile in profiles
            if not is_withdrawn_programme_status(getattr(profile, "programme_status", None))]


def visible_coach_events(events, withdrawn_learner_ids):
    hidden = {str(learner_id) for learner_id in withdrawn_learner_ids}
    return [event for event in events if str(event.get("learnerId") or "") not in hidden]
