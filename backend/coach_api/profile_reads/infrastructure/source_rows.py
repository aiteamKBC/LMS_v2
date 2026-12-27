"""The Created_users source row behind each caseload profile: the batched lookup by
stable enrolment id, the row a learner's type prefers, and its calendar identity.
"""

from coach_api.caseload.domain.learner_rows import profile_prefers_apprenticeship_source
from coach_api.shared.domain.values import clean_text
from learner_api.models import CommercialUser
from learner_api.models import EnrolmentUser
from learner_api.models import LearnerProfile
from types import SimpleNamespace



# Created_users columns no caseload reader uses: the retired plan JSON
# (Training_plan / Learning_plan, ~80 KB a learner), Free_courses and the
# Modules / Weeks / Components text copies. Pacing and targets read the
# canonical plan installed below, so loading these only shipped 12-24 MB per
# coach (5-18 s on a slow link) for nothing.
CASELOAD_SOURCE_SKIPPED_FIELDS = frozenset({
    "training_plan", "learning_plan", "free_courses", "modules", "weeks", "components",
})


def caseload_source_fields() -> tuple[str, ...]:
    return tuple(
        field.name for field in EnrolmentUser._meta.concrete_fields
        if field.name not in CASELOAD_SOURCE_SKIPPED_FIELDS
    )


def fetch_source_schedule_rows(
    learners: list[LearnerProfile | SimpleNamespace],
    *, fields: tuple[str, ...] | None = None,
) -> tuple[dict[int, CommercialUser], dict[int, EnrolmentUser]]:
    """Map profile ids to Created_users rows using stable enrolment ids."""
    if not learners:
        return {}, {}

    profile_ids_by_enrolment = {
        int(getattr(learner, "enrolment_id")): int(learner.id)
        for learner in learners
        if getattr(learner, "id", None) is not None
        and getattr(learner, "enrolment_id", None) is not None
    }
    if not profile_ids_by_enrolment:
        return {}, {}

    from coach_api.services.dashboard.timing import dashboard_stage

    # Evaluate inside the measured boundary. QuerySet construction does not
    # touch Postgres and cannot detect a broken SSL connection.
    with dashboard_stage("source_schedule_query") as stats:
        source_query = EnrolmentUser.all_learners.filter(pk__in=profile_ids_by_enrolment)
        if fields is not None:
            source_query = source_query.only(*fields)
        source_rows = list(source_query)
        stats["row_count"] = len(source_rows)

    commercial_rows = {}
    enrolment_rows = {}
    for row in source_rows:
        profile_id = profile_ids_by_enrolment.get(int(row.id))
        if profile_id is None:
            continue
        if clean_text(row.learner_type).casefold() == "commercial":
            commercial_rows[profile_id] = row
        else:
            enrolment_rows[profile_id] = row
    return commercial_rows, enrolment_rows


def resolve_caseload_source_row(
    learner: LearnerProfile | SimpleNamespace,
    *,
    commercial_rows: dict[int, CommercialUser] | None = None,
    enrolment_rows: dict[int, EnrolmentUser] | None = None,
) -> CommercialUser | EnrolmentUser | None:
    learner_id = getattr(learner, "id", None)
    if learner_id is None:
        return None
    if commercial_rows is None and enrolment_rows is None:
        commercial_rows, enrolment_rows = fetch_source_schedule_rows([learner])
    commercial_rows = commercial_rows or {}
    enrolment_rows = enrolment_rows or {}
    commercial_row = commercial_rows.get(learner_id)
    enrolment_row = enrolment_rows.get(learner_id)
    if profile_prefers_apprenticeship_source(learner):
        return enrolment_row or commercial_row
    return commercial_row or enrolment_row


def learner_calendar_source_identity(
    learner: LearnerProfile | SimpleNamespace,
    *,
    commercial_rows: dict[int, CommercialUser] | None = None,
    enrolment_rows: dict[int, EnrolmentUser] | None = None,
) -> tuple[str, int] | None:
    source = resolve_caseload_source_row(
        learner,
        commercial_rows=commercial_rows,
        enrolment_rows=enrolment_rows,
    )
    if source is None or not getattr(source, "id", None):
        return None
    kind = "commercial" if clean_text(getattr(source, "learner_type", "")).casefold() == "commercial" else "apprenticeship"
    return kind, int(source.id)


def build_learner_profile_map(rows: list[LearnerProfile]) -> dict[int, LearnerProfile]:
    learner_profile_map: dict[int, LearnerProfile] = {}
    for row in rows:
        try:
            learner_id = int(getattr(row, "id", 0) or 0)
        except (TypeError, ValueError):
            continue
        if learner_id > 0:
            learner_profile_map[learner_id] = row
    return learner_profile_map
