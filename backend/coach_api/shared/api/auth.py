"""Authentication and ownership boundary for the Coach workspace.

Coach data is keyed by ``curriculum.coaches.id``.  The authenticated staff email
is only the lookup input for that canonical row; compatibility APIs continue to
receive the canonical coach email as a derived projection.  Legacy
``owner_email``/``ownerEmail`` values are accepted only as an equality assertion
while the frontend is migrated away from sending them.

One deliberate exception exists: a ``super-admin`` may **read** a named coach's
workspace by asking for it explicitly with ``viewAsCoach``.  See
``coach_access_required`` for why that is a separate parameter and why it is
read-only.
"""

from __future__ import annotations

import functools
import json
import logging

from django.db import DatabaseError
from django.db.models.functions import Lower, Trim
from django.http import JsonResponse

from learner_api.constants import ACCESS_COACH, ACCESS_SUPER_ADMIN
from learner_api.models import PlacementCoach, StaffUser
from login.permissions import require_access
from login.security import normalize_email


logger = logging.getLogger("coach_api.auth")

#: Methods that only read.  A super-admin viewing a coach's workspace is held to
#: these; see ``coach_access_required``.
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def read_only_view(view):
    """Mark a POST view that changes nothing, for the view-as guard below.

    The guard refuses unsafe methods so a super-admin browsing a coach's
    workspace cannot leave writes recorded against that coach. A few endpoints
    are POST for reasons other than mutation -- a long computation whose inputs
    do not fit in a query string, for instance -- and refusing those protects
    nothing while making the workspace less useful than it should be.

    Apply this only where the view genuinely has no write path. It widens who
    may call the endpoint; it is not a way to get a write past the guard.
    """
    view.coach_view_as_safe = True
    return view


def attributed_write_view(view):
    """Mark a write a super-admin may make while viewing a coach's workspace.

    Distinct from ``read_only_view``: this view *does* change data. It is
    permitted because it records who actually made the change rather than
    crediting it to the coach whose workspace happens to be open -- which is
    the only thing the read-only rule was protecting.

    Apply it only to a view that reads ``coach_view_as`` / ``coach_view_as_admin``
    and stamps the real actor. A view that simply writes under the coach's name
    must stay refused, or the audit trail starts recording decisions that the
    named coach never made.
    """
    view.coach_view_as_attributed = True
    return view

#: The parameter a super-admin uses to name whose workspace to open.  Distinct
#: from the legacy ``owner_email`` on purpose — that one is an assertion about
#: the caller's own identity and stays refused for everybody else.
_VIEW_AS_KEYS = ("viewAsCoach", "view_as_coach")

_LEGACY_OWNER_KEYS = ("owner_email", "ownerEmail")


def _invalidate_dashboard_after_mutation(view, request, response, coach_identity: str):
    """One post-success invalidation hook for every Coach workspace write."""
    if (
        request.method not in _SAFE_METHODS
        and not getattr(view, "coach_view_as_safe", False)
        and getattr(response, "status_code", 500) < 400
    ):
        from coach_api.dashboard_cache import invalidate_coach_dashboard_cache
        from coach_api.dashboard_refresh import schedule_coach_dashboard_refresh
        invalidate_coach_dashboard_cache(coach_identity)
        schedule_coach_dashboard_refresh(coach_identity, reason="coach-mutation")
    return response


def _forbidden(*, code: str = "forbidden", message: str | None = None):
    return JsonResponse(
        {
            "error": message or "Coach access is required.",
            "code": code,
            "requiredRole": [ACCESS_COACH],
        },
        status=403,
    )


def _json_payload(request) -> dict:
    content_type = (request.content_type or "").split(";", 1)[0].strip().lower()
    if content_type != "application/json" or not request.body:
        return {}
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (TypeError, ValueError, UnicodeDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _request_values(request, keys: tuple[str, ...]) -> list:
    values: list = []
    for key in keys:
        values.extend(request.GET.getlist(key))

    payload = _json_payload(request)
    for key in keys:
        if key in payload:
            values.append(payload.get(key))
    return values


def _legacy_owner_values(request) -> list:
    return _request_values(request, _LEGACY_OWNER_KEYS)


def _requested_view_as_email(request) -> str:
    for value in _request_values(request, _VIEW_AS_KEYS):
        candidate = normalize_email(value)
        if candidate:
            return candidate
    return ""


def _staff_access(staff) -> str:
    """The access this staff row should be treated as holding HERE.

    An account may hold several grants. Coach is reported whenever it is one of
    them, so somebody who both coaches a caseload and teaches a group reaches
    the coach workspace regardless of which grant is their primary. Otherwise
    the primary is reported unchanged, which is what callers comparing against
    ACCESS_SUPER_ADMIN and the rest expect.
    """
    from login.identity import accesses_for_staff

    accesses = accesses_for_staff(staff)
    if ACCESS_COACH in accesses:
        return ACCESS_COACH
    return (getattr(staff, "access", "") or "").strip().lower()


def _find_coach_staff(email: str):
    """The staff row for ``email``, but only if it actually holds Coach access.

    Matched on the normalised address rather than the raw column: the staff table
    is free text, so the same address turns up with stray whitespace or mixed
    case across records.
    """
    if not email:
        return None
    # Coach may be held as the primary grant OR as an additional one, so the
    # match cannot be an equality on "Access" alone: a tutor who also coaches
    # would be invisible here and an administrator could not open their
    # workspace. The candidates are narrowed in SQL by address, then the
    # authoritative membership test is applied in Python, so the two columns are
    # combined in exactly one place (login.identity.accesses_for_staff).
    from login.identity import accesses_for_staff

    candidates = (
        StaffUser.objects.annotate(staff_email_key=Lower(Trim("email")))
        .filter(staff_email_key=email)
        .only("id", "email", "access", "access_extra", "username")
    )
    for staff in candidates:
        if ACCESS_COACH in accesses_for_staff(staff):
            return staff
    return None


def _find_canonical_coach(email: str):
    """Return exactly one canonical Coach row for an authenticated address."""
    if not email:
        return None
    matches = list(
        PlacementCoach.objects.filter(email__iexact=email)
        .only("id", "name", "email", "status")[:2]
    )
    return matches[0] if len(matches) == 1 else None


def _install_coach_identity(request, *, staff, email: str):
    try:
        coach = _find_canonical_coach(email)
    except DatabaseError:
        logger.exception("canonical_coach_lookup_failed staff_id=%s", staff.id)
        return _forbidden(
            code="coach_lookup_unavailable",
            message="Unable to confirm the canonical Coach identity right now.",
        )
    if coach is None:
        return _forbidden(
            code="coach_identity_unavailable",
            message="The account is not linked to one canonical Coach identity.",
        )
    canonical_email = normalize_email(coach.email)
    if not canonical_email:
        return _forbidden(message="The canonical Coach identity has no email address.")
    request.coach_staff = staff
    request.coach = coach
    request.coach_id = coach.pk
    request.coach_email = canonical_email
    return None


def _legacy_owner_mismatch(request, canonical_email: str):
    for supplied in _legacy_owner_values(request):
        if normalize_email(supplied) != canonical_email:
            return _forbidden(
                code="coach_identity_mismatch",
                message="The requested Coach identity does not match the authenticated session.",
            )
    return None


def coach_access_required(view):
    """Require a real Coach session and attach its canonical server identity.

    ``require_access`` supplies the standard 401/403 behavior and refreshes the
    grant from ``Staff_users``.  Its documented super-admin bypass is then
    narrowed here: an ordinary Coach route is not an implicit impersonation
    mechanism, so a super-admin receives a Coach identity only when the request
    **names** the coach it wants through ``viewAsCoach``.

    That view-as path is read-only.  A super-admin may already change any record
    on the platform, but a write issued through these routes would be recorded
    against the coach whose workspace is open — a booked session, an approved
    absence, a marking decision — with nothing in the data to show that somebody
    else made it.  Refusing unsafe methods keeps the audit trail honest; the
    admin surfaces remain the place to edit.

    Without ``viewAsCoach`` a super-admin is refused with
    ``coach_selection_required``, which is what tells the workspace to show its
    coach picker rather than an empty dashboard.
    """

    @functools.wraps(view)
    def scoped(request, *args, **kwargs):
        account = request.login_account
        # Set on every path, so a view can read them without a getattr default.
        request.coach_view_as = False
        request.coach_view_as_admin = None

        if account.subject_type != "staff":
            return _forbidden()

        staff = (
            StaffUser.objects.filter(pk=account.subject_id)
            .only("id", "email", "access", "username")
            .first()
        )
        if staff is None:
            return _forbidden()

        access = _staff_access(staff)
        requested_view_as = _requested_view_as_email(request)

        if access == ACCESS_SUPER_ADMIN:
            if not requested_view_as:
                return _forbidden(
                    code="coach_selection_required",
                    message="Choose a coach to open their workspace.",
                )
            if (
                request.method not in _SAFE_METHODS
                and not getattr(view, "coach_view_as_safe", False)
                and not getattr(view, "coach_view_as_attributed", False)
            ):
                return _forbidden(
                    code="coach_view_as_read_only",
                    message=(
                        "A coach's workspace opens read-only. "
                        "Make changes from the admin area instead."
                    ),
                )

            try:
                coach = _find_coach_staff(requested_view_as)
            except DatabaseError:
                logger.exception("coach_view_as_lookup_failed admin_staff_id=%s", staff.id)
                return _forbidden(
                    code="coach_lookup_unavailable",
                    message="Unable to confirm that account's Coach access right now.",
                )
            if coach is None:
                return _forbidden(
                    code="coach_not_found",
                    message="That account does not have Coach access.",
                )

            identity_error = _install_coach_identity(
                request, staff=coach, email=normalize_email(coach.email),
            )
            if identity_error is not None:
                return identity_error
            canonical_email = request.coach_email

            mismatch = _legacy_owner_mismatch(request, canonical_email)
            if mismatch is not None:
                return mismatch

            request.coach_view_as = True
            request.coach_view_as_admin = staff
            logger.info(
                "coach_view_as admin_staff_id=%s coach_staff_id=%s path=%s",
                staff.id,
                coach.id,
                request.path,
            )
            return _invalidate_dashboard_after_mutation(
                view, request, view(request, *args, **kwargs), canonical_email,
            )

        if access != ACCESS_COACH:
            return _forbidden()

        staff_email = normalize_email(staff.email)
        if not staff_email:
            return _forbidden(message="The authenticated Coach account has no email address.")

        # A coach naming somebody else — through either parameter — is refused
        # rather than quietly served their own data, matching how the legacy
        # ``owner_email`` assertion has always been treated.
        if requested_view_as and requested_view_as != staff_email:
            return _forbidden(
                code="coach_identity_mismatch",
                message="The requested Coach identity does not match the authenticated session.",
            )

        identity_error = _install_coach_identity(request, staff=staff, email=staff_email)
        if identity_error is not None:
            return identity_error
        canonical_email = request.coach_email
        mismatch = _legacy_owner_mismatch(request, canonical_email)
        if mismatch is not None:
            return mismatch

        return _invalidate_dashboard_after_mutation(
            view, request, view(request, *args, **kwargs), canonical_email,
        )

    return require_access(ACCESS_COACH)(scoped)


def authenticated_coach_email(request) -> str:
    """Return the canonical identity installed by ``coach_access_required``."""

    return request.coach_email


def authenticated_coach_id(request) -> str:
    """Return the canonical ``curriculum.coaches.id`` installed by the guard."""

    return request.coach_id


def is_coach_view_as(request) -> bool:
    """True when a super-admin is reading somebody else's coach workspace."""

    return bool(getattr(request, "coach_view_as", False))
