"""The learner's employer context for the prompt."""
from coach_api.ai_feedback.domain.draft_values import _s
from django.db import DatabaseError


def load_employer_context(learner_kind, learner_id):
    """Read only the organisation/employer linked to this authorised submission.

    The submission's learner ID is a Created_users ID, not a LearnerProfile ID.
    Employer groups can contain several organisations; use the learner's saved
    organisation name to disambiguate, or a single linked group when absent.
    Never discover an employer by name or treat their contact name as a company.
    """
    from learner_api.models import CommercialUser, Employer, EnrolmentUser, Organisation

    model = {"apprenticeship": EnrolmentUser, "commercial": CommercialUser}.get(learner_kind)
    if model is None or not _s(learner_id).isdigit():
        return {}

    try:
        learner = model.objects.filter(pk=int(learner_id)).values(
            "organization", "employer", "employer_id",
        ).first()
        if learner is None:
            return {}
        context = {
            "company_name": _s(learner["organization"]),
            "employer_name": _s(learner["employer"]),
        }
        employer = None
        if learner["employer_id"]:
            employer = Employer.objects.filter(pk=learner["employer_id"]).values(
                "first_name", "surname", "employer_group_ids",
            ).first()
        if employer is not None:
            context["employer_name"] = " ".join(
                name for name in (_s(employer["first_name"]), _s(employer["surname"])) if name
            ) or context["employer_name"]
            group_ids = sorted({
                int(value) for value in (employer["employer_group_ids"] or [])
                if _s(value).isdigit()
            })
            if group_ids and (context["company_name"] or len(group_ids) == 1):
                organisations = Organisation.objects.filter(pk__in=group_ids)
                if context["company_name"]:
                    organisations = organisations.filter(name__iexact=context["company_name"])
                matches = list(organisations.values("name", "website")[:2])
                if len(matches) == 1:
                    context["company_name"] = _s(matches[0]["name"]) or context["company_name"]
                    context["company_website"] = _s(matches[0]["website"])
        return {key: value for key, value in context.items() if value}
    except DatabaseError as exc:
        # A failed lookup is not evidence that the learner has no employer.
        raise RuntimeError("The learner's organisation and employer context could not be loaded.") from exc
