"""Per-account staff access and learner type lookups added to account rows.

Moved from login/platform_admin.py unchanged.
"""
from django.db import DatabaseError, transaction


def _staff_access_map(accounts):
    """{subject_id: {"access": primary, "accesses": [...]}} for this page.

    One query for the page rather than one per row: the accounts list is the
    console's busiest table and an N+1 here is felt immediately.

    Both are carried because they answer different questions: ``access`` is
    where the account lands at sign-in, ``accesses`` is everything it may reach.
    A row showing only the primary would hide the second grant a person holds.
    """
    ids = [a.subject_id for a in accounts if a.subject_type == "staff"]
    if not ids:
        return {}
    from learner_api.constants import ACCESS_CHOICES
    from learner_api.models import StaffUser

    from login.workspace_grants import staff_accesses, with_coach_grants

    try:
        with transaction.atomic(using="enrolment"):
            rows = list(
                with_coach_grants(StaffUser.objects.filter(pk__in=ids)).only(
                    "pk", "access", "access_extra"
                )
            )
        return {
            row.pk: {
                "access": '' if (row.access or '').strip().lower() == 'coach' and not row._coach_access_enabled else (row.access or "").strip().lower(),
                "accesses": [
                    value for value in ACCESS_CHOICES if value in staff_accesses(row)
                ],
            }
            for row in rows
        }
    except DatabaseError:
        # The list is still worth showing without the grants.
        return {}


def _learner_type_map(accounts):
    """{subject_id: "apprenticeship"|"commercial"} for the learner accounts here.

    The console links a learner's name to their record board, and that board
    reads its documents by kind — so the kind has to travel with the row. Read
    through ``all_learners`` because the default manager hides commercial rows,
    which are precisely the ones this answers differently.
    """
    ids = [a.subject_id for a in accounts if a.subject_type == "learner"]
    if not ids:
        return {}
    from learner_api.models import EnrolmentUser

    try:
        with transaction.atomic(using="enrolment"):
            rows = (
                EnrolmentUser.all_learners.filter(pk__in=ids)
                .values_list("pk", "learner_type")
            )
        # Blank means apprenticeship: the column was backfilled and the model
        # defaults it on save, so only commercial is ever stated explicitly.
        return {
            pk: ("commercial" if (kind or "").strip().lower() == "commercial" else "apprenticeship")
            for pk, kind in rows
        }
    except DatabaseError:
        return {}


def _row_extras(accounts):
    """The per-page lookups ``_account_json`` needs, in one object.

    Two queries for a page of rows, gathered here so every caller — the list
    and the three single-account actions — hands the serializer the same shape
    and no row comes back missing a field the table reads.
    """
    return {
        "access": _staff_access_map(accounts),
        "learner_type": _learner_type_map(accounts),
    }
