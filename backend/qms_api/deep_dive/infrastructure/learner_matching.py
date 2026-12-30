"""Match Deep Dive rows to LMS learners and to their learner-directory rows."""
from django.db import DatabaseError
from qms_api.deep_dive.domain.record_fields import _normal, _text


def _lms_matches(records):
    """Match imported rows with one bounded read from the learner database."""
    try:
        from enrolment_api.models import WizardPlr
        from learner_api.models import EnrolmentUser

        learners = list(EnrolmentUser.all_learners.only("id", "username", "email", "reference_number", "date_of_birth"))
        ulns = {
            str(learner_id): _text(uln, 64)
            for learner_id, uln in WizardPlr.objects.filter(learner_kind="apprenticeship").values_list("enrolment_id", "uln")
            if _text(uln, 64)
        }
    except (DatabaseError, LookupError):
        return {}

    by_uln = {value: str(learner.id) for learner in learners if (value := ulns.get(str(learner.id)))}
    by_reference = {_normal(getattr(learner, "reference_number", "")): str(learner.id) for learner in learners if _normal(getattr(learner, "reference_number", ""))}
    by_email = {_normal(getattr(learner, "email", "")): str(learner.id) for learner in learners if _normal(getattr(learner, "email", ""))}
    by_name = {_normal(getattr(learner, "username", "")): str(learner.id) for learner in learners if _normal(getattr(learner, "username", ""))}

    matches = {}
    for row in records:
        uln = _text(row.get("uln"), 64)
        name = _normal(row.get("fullName") or f"{row.get('firstName', '')} {row.get('surname', '')}")
        reference = _normal(row.get("reference"))
        email = _normal(row.get("email"))
        match = by_uln.get(uln) or by_reference.get(reference) or by_email.get(email) or by_name.get(name)
        if match:
            matches[row.get("identityKey")] = match
    return matches


def _deep_dive_name_key(value):
    return _text(value).strip().lower()


def _directory_rows_for_records(rows):
    """The learner-directory row for each Deep Dive record, read for these learners only.

    The table used to download the whole learner directory to enrich a few
    dozen rows. This applies the same mapper and the same matching (LMS id,
    then the exact learner name; the later learner wins a shared name) to the
    learners the records actually reference.
    """
    from django.db.models.functions import Lower, Trim
    from learner_api.directory import learner_directory_queryset
    from learner_api.mappers import to_list_row

    ids = set()
    for row in rows:
        try:
            if row.lms_learner_id is not None:
                ids.add(int(row.lms_learner_id))
        except (TypeError, ValueError):
            continue
    by_id = {}
    if ids:
        by_id = {learner.id: to_list_row(learner) for learner in learner_directory_queryset().filter(id__in=ids)}

    def linked(row):
        try:
            return by_id.get(int(row.lms_learner_id)) if row.lms_learner_id is not None else None
        except (TypeError, ValueError):
            return None

    names = {_deep_dive_name_key(row.full_name) for row in rows if linked(row) is None} - {""}
    by_name = {}
    if names:
        named = learner_directory_queryset().annotate(_deep_dive_name=Lower(Trim("username"))).filter(_deep_dive_name__in=names)
        for learner in named:  # ordered by id, so a later learner replaces an earlier namesake
            by_name[_deep_dive_name_key(learner.username)] = to_list_row(learner)
    matched = {}
    for row in rows:
        learner = linked(row) or by_name.get(_deep_dive_name_key(row.full_name))
        if learner:
            matched[str(row.id)] = learner
    return matched
