"""Give a tutor or coach created in Users their curriculum record.

A staff account lives in enrolment."Staff_users", but curriculum and the coach
workspace key people by ``curriculum.tutors.id`` / ``curriculum.coaches.id``:
``modules.tutor_id``, ``learners.coach_id``, ``group_coaches`` and every
``Coach.*`` table point there, and the coach workspace resolves the signed-in
coach by email in ``curriculum.coaches``. Before this module those rows were
only minted lazily, the first time somebody was assigned in curriculum, so a
coach created in Users was refused their own workspace until then.

Here the row is ensured when the account is created, or when tutor/coach access
is granted later. Matching is by email (case-insensitive), so an existing row is
reused rather than duplicated; a same-named row with no email recorded gets the
address filled in. Nothing is ever deleted or archived here: revoking access
leaves the curriculum record, which history and foreign keys still point at.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from django.db import DatabaseError, connections, transaction

from login.identity import accesses_for_staff

from .constants import ACCESS_COACH, ACCESS_TUTOR

logger = logging.getLogger(__name__)

# access -> (table, id prefix, response key)
_PROFILE_TABLES = (
    (ACCESS_TUTOR, "tutors", "TUTOR", "tutorId"),
    (ACCESS_COACH, "coaches", "COACH", "coachId"),
)


def _text(value):
    return str(value or "").strip()


def _ensure_row(cursor, table, prefix, name, email):
    qualified = f'"curriculum"."{table}"'
    cursor.execute(
        f"select id from {qualified} where lower(btrim(email)) = lower(%s) "
        f"order by (status = 'active') desc, id limit 1",
        [email],
    )
    found = cursor.fetchone()
    if found:
        return found[0], False
    if name:
        # A row curriculum minted from a typed name, before anyone recorded the
        # address: the same person, so it is completed instead of duplicated.
        cursor.execute(
            f"select id from {qualified} where lower(btrim(name)) = lower(%s) "
            f"and btrim(coalesce(email, '')) = '' order by (status = 'active') desc, id limit 1",
            [name],
        )
        found = cursor.fetchone()
        if found:
            cursor.execute(
                f"update {qualified} set email = %s, updated_at = now() where id = %s",
                [email, found[0]],
            )
            return found[0], False
    new_id = f"{prefix}-{datetime.now(timezone.utc):%Y%m%d%H%M%S%f}{uuid.uuid4().hex[:6].upper()}"
    cursor.execute(
        f"insert into {qualified} (id, name, email, status, created_at, updated_at) "
        f"values (%s, %s, %s, 'active', now(), now())",
        [new_id, name or email, email],
    )
    return new_id, True


def ensure_staff_curriculum_profiles(staff, *, using=None):
    """Ensure ``curriculum.tutors`` / ``curriculum.coaches`` rows for ``staff``.

    Returns ``{"tutorId", "coachId", "created": [...], "error"}``; ids are None
    for a grant the account does not hold. Never raises: the staff record is
    already saved, so a failure here is reported beside it, not instead of it.
    """
    result = {"tutorId": None, "coachId": None, "created": [], "error": None}
    accesses = accesses_for_staff(staff)
    wanted = [spec for spec in _PROFILE_TABLES if spec[0] in accesses]
    if not wanted:
        return result
    email = _text(getattr(staff, "email", ""))
    name = _text(getattr(staff, "username", "")) or _text(getattr(staff, "preferred_name", ""))
    if not email:
        result["error"] = "The account has no email address, so no curriculum record was created."
        return result
    alias = using or getattr(getattr(staff, "_state", None), "db", None) or "default"
    connection = connections[alias]
    if connection.vendor != "postgresql":
        return result
    try:
        with transaction.atomic(using=alias), connection.cursor() as cursor:
            for _access, table, prefix, key in wanted:
                row_id, created = _ensure_row(cursor, table, prefix, name, email)
                result[key] = row_id
                if created:
                    result["created"].append(table)
    except DatabaseError:
        logger.exception("staff_curriculum_profile_failed staff_id=%s", getattr(staff, "pk", None))
        result["tutorId"] = result["coachId"] = None
        result["created"] = []
        result["error"] = "The curriculum tutor/coach record could not be created."
        return result
    if result["created"]:
        _invalidate_curriculum_reads()
    return result


def _invalidate_curriculum_reads():
    try:
        from curriculum_api.catalogue.infrastructure.placement_reads import invalidate
        invalidate()
    except Exception:  # pragma: no cover - cache drop is best effort
        logger.exception("staff_curriculum_profile_invalidate_failed")


def sync_staff_curriculum_profiles(staff, *, old_email, old_name, using=None):
    """Carry a staff email/name edit onto their curriculum.tutors/coaches rows.

    The rows are found by the OLD email, in both tables whatever the account's
    current access: a revoked tutor's row is still theirs and history points at
    it. The name follows the directory (``username``), which is what curriculum
    shows.

    An email change is skipped for a table, and reported, when:
      * another staff account still uses the old address — the row is shared
        and moving it would take it away from that colleague; or
      * another row in that table already holds the new address — two rows for
        one email break the coach workspace's sign-in lookup.

    Returns ``{"updated": [...tables], "skipped": [...messages], "error"}``.
    Never raises: the staff record is already saved.
    """
    result = {"updated": [], "skipped": [], "error": None}
    old_email = _text(old_email)
    new_email = _text(getattr(staff, "email", ""))
    new_name = _text(getattr(staff, "username", "")) or _text(getattr(staff, "preferred_name", ""))
    email_changed = bool(new_email) and old_email.lower() != new_email.lower()
    name_changed = bool(new_name) and _text(old_name) != new_name
    if not old_email or not (email_changed or name_changed):
        return result
    alias = using or getattr(getattr(staff, "_state", None), "db", None) or "default"
    connection = connections[alias]
    if connection.vendor != "postgresql":
        return result
    try:
        with transaction.atomic(using=alias), connection.cursor() as cursor:
            cursor.execute(
                'select count(*) from enrolment."Staff_users" '
                'where lower(btrim("Email")) = lower(%s) and id <> %s',
                [old_email, staff.pk],
            )
            shared = cursor.fetchone()[0] > 0
            if shared:
                # The other account keeps the row, name included: it is theirs too.
                result["skipped"].append(
                    "Another staff account still uses the old email, so its "
                    "curriculum tutor/coach record was left unchanged."
                )
                return result
            for _access, table, _prefix, _key in _PROFILE_TABLES:
                qualified = f'"curriculum"."{table}"'
                cursor.execute(
                    f"select id from {qualified} where lower(btrim(email)) = lower(%s)",
                    [old_email],
                )
                ids = [row[0] for row in cursor.fetchall()]
                if not ids:
                    continue
                move_email = email_changed
                if move_email:
                    cursor.execute(
                        f"select 1 from {qualified} where lower(btrim(email)) = lower(%s) "
                        f"and not (id = any(%s)) limit 1",
                        [new_email, ids],
                    )
                    if cursor.fetchone():
                        move_email = False
                        result["skipped"].append(
                            f"Another curriculum {table[:-1]} record already uses "
                            f"{new_email}, so the email there was not changed."
                        )
                sets, params = [], []
                if move_email:
                    sets.append("email = %s")
                    params.append(new_email)
                if name_changed:
                    sets.append("name = %s")
                    params.append(new_name)
                if not sets:
                    continue
                cursor.execute(
                    f"update {qualified} set {', '.join(sets)}, updated_at = now() "
                    f"where id = any(%s)",
                    [*params, ids],
                )
                result["updated"].append(table)
    except DatabaseError:
        logger.exception("staff_curriculum_sync_failed staff_id=%s", getattr(staff, "pk", None))
        result["updated"] = []
        result["error"] = "The curriculum tutor/coach record could not be updated."
        return result
    if result["updated"]:
        _invalidate_curriculum_reads()
    return result
