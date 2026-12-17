"""Resolve the Aptem ids behind a coach's caseload."""

from coach_api.shared.infrastructure.log import logger
from django.db import DatabaseError
from learner_api.models import EnrolmentUser
from learner_api.student_activity_access import student_activity_available


class ReviewEnrolmentIdentityUnavailable(DatabaseError):
    """A successful identity lookup found missing referenced enrolment rows."""

    def __init__(self, profile_ids):
        super().__init__("Review enrolment identity unavailable")
        self.profile_ids = frozenset(profile_ids)


def fetch_caseload_aptem_ids(learners, *, strict=False) -> dict[int, int]:
    """LearnerProfile id -> Aptem id, loading only the columns that needs.

    ``fetch_source_schedule_rows`` answers the same identity question but
    selects whole ``Created_users`` rows -- a very wide table -- because its
    callers go on to read schedule fields. The audit lookups only need the
    Aptem bridge, so this deferred-column variant keeps the dashboard's first
    paint from paying for columns nobody reads.
    """
    learners = list(learners or [])
    profile_ids_by_enrolment = {
        int(learner.enrolment_id): int(learner.id)
        for learner in learners or []
        if getattr(learner, "id", None) is not None
        and getattr(learner, "enrolment_id", None) is not None
    }
    if not profile_ids_by_enrolment:
        return {}
    try:
        source_rows = (
            EnrolmentUser.all_learners
            .filter(pk__in=profile_ids_by_enrolment)
            .values_list("id", "aptem_id")
        )
        pairs = list(source_rows)
    except DatabaseError as exc:
        if strict:
            raise
        logger.warning("Could not resolve caseload Aptem ids: %s", exc)
        return {}

    missing_enrolments = set(profile_ids_by_enrolment) - {int(pk) for pk, _ in pairs}
    if strict and missing_enrolments:
        raise ReviewEnrolmentIdentityUnavailable(
            int(learner.id) for learner in learners
            if getattr(learner, "id", None) is not None
            and getattr(learner, "enrolment_id", None) is not None
            and int(learner.enrolment_id) in missing_enrolments
        )
    aptem_by_profile: dict[int, int] = {}
    for enrolment_id, aptem_id in pairs:
        profile_id = profile_ids_by_enrolment.get(int(enrolment_id))
        if profile_id is None or not student_activity_available(aptem_id):
            continue
        aptem_by_profile[profile_id] = int(str(aptem_id).strip())
    return aptem_by_profile


def resolve_effective_aptem_ids(rows, *, strict=False) -> tuple[dict[int, int], set[int]]:
    """Resolve Aptem identity by stable ids only.

    Created_users.aptem_id is authoritative when present and the profile copy
    is a legacy fallback.  A disagreement is not guessed through: the learner
    is returned in the conflict set and belongs to neither review source until
    the identity is corrected.
    """
    from coach_api.review_sources import resolve_review_source

    rows = list(rows or [])
    unresolved = [row for row in rows if getattr(row, "_caseload_source", None) is None]
    fetched = (fetch_caseload_aptem_ids(unresolved, strict=True) if strict else fetch_caseload_aptem_ids(unresolved)) if unresolved else {}
    aptem_by_profile: dict[int, int] = {}
    conflicts: set[int] = set()
    for row in rows:
        profile_id = getattr(row, "id", None)
        if profile_id is None:
            continue
        profile_id = int(profile_id)
        source_row = getattr(row, "_caseload_source", None)
        source_raw = getattr(source_row, "aptem_id", None) if source_row is not None else fetched.get(profile_id)
        profile_raw = getattr(row, "aptem_id", None)
        source = resolve_review_source(source_raw, profile_raw)
        if source.kind == "conflict":
            conflicts.add(profile_id)
            continue
        if source.kind == "aptem":
            aptem_by_profile[profile_id] = source.aptem_id
    return aptem_by_profile, conflicts


def caseload_aptem_ids(rows) -> dict[int, int]:
    """Map LearnerProfile id -> Aptem id for a caseload.

    Prefer the enrolment source row and use LearnerProfile.aptem_id only as the
    legacy fallback. Learners with no Aptem link or conflicting ids are absent.
    """
    aptem_by_profile, _conflicts = resolve_effective_aptem_ids(rows)
    return aptem_by_profile
