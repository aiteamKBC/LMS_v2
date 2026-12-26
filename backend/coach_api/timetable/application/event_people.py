"""Who an event is about: the learner's type and enrolment, and the employer contact a
Progress Review invite goes to.
"""

import re
from coach_api.shared.domain.values import (
    clean_email,
    clean_text,
    contact_value,
    iter_contact_dicts,
    row_value,
)
from types import SimpleNamespace

from django.db import DatabaseError
from learner_api.models import CommercialUser, Employer, EnrolmentUser, LearnerProfile


def learner_employer_attendee(
    learner: LearnerProfile | SimpleNamespace,
    source_row: CommercialUser | EnrolmentUser | SimpleNamespace | dict | None = None,
    *, employers_by_id: dict | None = None, employers=None,
) -> dict[str, str]:
    """Best effort employer contact for Progress Review invites.

    The active LearnerProfile mirror intentionally stays lean, so employer
    contact details are resolved from the learner's source row when available.
    """

    source = source_row or getattr(learner, "_caseload_source", None)
    fallback_name = (
        clean_text(row_value(source, "line_manager", "Line_manager", "manager_name", "ManagerName", "Manager Name"))
        or clean_text(row_value(source, "employer", "Employer", "organization", "OrganizationName", "OrganisationName"))
    )

    employer_id = row_value(source, "employer_id", "Employer_id", "employerId", "EmployerId")
    if employer_id not in (None, ""):
        try:
            if employers_by_id is not None:
                employer = employers_by_id.get(int(employer_id))
            elif employers is not None:
                employer = employers.get(str(int(employer_id)))
            else:
                employer = Employer.objects.filter(pk=employer_id).only("first_name", "surname", "email").first()
        except (DatabaseError, ValueError, TypeError):
            employer = None
        if employer is not None:
            employer_email = clean_email(getattr(employer, "email", None))
            employer_name = clean_text(getattr(employer, "full_name", None)) or fallback_name
            if employer_email:
                return {"name": employer_name or employer_email, "email": employer_email}
            fallback_name = employer_name or fallback_name

    direct_candidates = [
        (
            row_value(source, "employer_email", "Employer Email", "EmployerEmail"),
            fallback_name,
        ),
        (
            row_value(source, "manager_email", "ManagerEmail", "Manager Email"),
            clean_text(row_value(source, "manager_name", "ManagerName", "Manager Name")) or fallback_name,
        ),
    ]
    for email_value, name_value in direct_candidates:
        email = clean_email(email_value)
        if email:
            name = clean_text(name_value) or email
            return {"name": name, "email": email}

    contacts = row_value(source, "contacts", "Contacts")
    contact_candidates = []
    for contact in iter_contact_dicts(contacts):
        email = clean_email(
            contact_value(
                contact,
                "email",
                "Email",
                "contactEmail",
                "contact_email",
                "Contact_email",
                "Contact Email",
                "lineManagerEmail",
                "line_manager_email",
                "Line manager email",
            )
        )
        if not email:
            continue
        name = clean_text(
            contact_value(
                contact,
                "name",
                "Name",
                "fullName",
                "full_name",
                "Contact_name",
                "Contact Name",
                "lineManagerName",
                "Line manager name",
            )
        )
        role = clean_text(contact_value(contact, "type", "role", "Contact_role", "Contact Role"))
        priority = 0 if re.search(r"employer|manager", role, re.IGNORECASE) else 1
        contact_candidates.append((priority, name or fallback_name or email, email))

    if contact_candidates:
        _priority, name, email = sorted(contact_candidates, key=lambda item: item[0])[0]
        return {"name": name, "email": email}

    return {}


def learner_detail_identity(learner: LearnerProfile | None) -> dict[str, str | None]:
    if learner is None:
        return {"learnerType": None, "enrolmentId": None}

    learner_type = (
        "commercial"
        if clean_text(getattr(learner, "learner_type", None)).casefold() == "commercial"
        else "apprenticeship"
    )
    enrolment_id = clean_text(getattr(learner, "enrolment_id", None))
    return {
        "learnerType": learner_type,
        "enrolmentId": enrolment_id or None,
    }
