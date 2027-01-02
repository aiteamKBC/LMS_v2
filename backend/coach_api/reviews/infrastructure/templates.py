"""Review templates, titles and curriculum review occurrences."""

from coach_api.reviews.domain.types import EVENT_TYPE_FALLBACK_TITLES
from coach_api.reviews.domain.types import review_type_event_fields
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.log import logger
from curriculum_api.catalogue.infrastructure.hierarchy_composition import programme_config_by_identifier
from curriculum_api.catalogue.domain.hierarchy_values import programme_config_id
from curriculum_api.catalogue.domain.values import slugify as curriculum_slugify
from datetime import date
from datetime import timedelta
import curriculum_api.review_management.application.learner_occurrences as review_application_learner_occurrences
import curriculum_api.review_management.infrastructure.template_rows as review_infrastructure_template_rows


# Legacy fixed-interval constant. No longer the source of truth for MCM/PR
# occurrence dates -- see resolve_curriculum_review_occurrences, which reads
# recurrence/eligibility from curriculum.review_templates instead. A Review
# Type never implies a recurrence: Curriculum's schedule is the only source
# of truth for when a Review of any type happens. Kept only as the fallback
# numbering base for progress_reviews_api.period's PPTX pack generation until
# a programme's Progress Review template is configured in Curriculum (see
# that module for why the two must agree). There is no MCM equivalent left:
# the old 30-day constant had no other consumer and has been removed.
TIMETABLE_PROGRESS_REVIEW_INTERVAL = timedelta(weeks=12)


def review_type_fields_by_template(template_ids) -> dict:
    """{review_template_id: review_type_event_fields(...)} for a batch of rows.

    A STORED calendar row links to Curriculum only by ``review_template_id``,
    so its classification is whatever that template points at right now --
    reclassifying a Review in Curriculum re-buckets its existing events, which
    is the intent (Review Type is routing metadata; the frozen
    definition_snapshot on a review instance is what protects the answers).

    Batched deliberately: one pass over the wanted templates plus one tiny
    catalogue read, rather than a pair of queries per event.
    """
    wanted = {clean_text(template_id) for template_id in template_ids if clean_text(template_id)}
    if not wanted:
        return {}
    try:
        import curriculum_api.review_management.infrastructure.type_rows as review_infrastructure_type_rows

        type_index = review_infrastructure_type_rows.review_type_index()
        resolved = {}
        for template_row in review_infrastructure_template_rows.get_review_template_rows(
            f"id in ({', '.join(['%s'] * len(wanted))})", sorted(wanted), include_deleted=True,
        ):
            template_id = template_row['id']
            type_row = type_index.get(clean_text(template_row.get("review_type_id")))
            if not type_row:
                continue
            resolved[template_id] = review_type_event_fields({
                "reviewTypeId": type_row.get("id"),
                "reviewTypeCode": type_row.get("code"),
                "reviewTypeName": type_row.get("name"),
                "reviewTypeIsSystem": type_row.get("is_system"),
            })
        return resolved
    except Exception:
        # Curriculum being unreachable costs the coach their Review filters,
        # never their calendar.
        logger.warning("Could not resolve Review Types for the coach calendar.", exc_info=True)
        return {}


def review_titles_by_template(template_ids) -> dict[str, str]:
    """Read live template names once for a calendar list, including retired templates."""
    wanted = sorted({clean_text(value) for value in template_ids if clean_text(value)})
    if not wanted:
        return {}
    return {
        row['id']: clean_text(row.get('name'))
        for row in review_infrastructure_template_rows.get_review_template_rows(
            f"id in ({', '.join(['%s'] * len(wanted))})", wanted, include_deleted=True,
        )
    }


def resolve_curriculum_programme_id(programme_name: str | None) -> str | None:
    """A learner's `programme` display name -> curriculum.programmes.programme_id.

    Returns None if the name does not resolve to any configured Curriculum
    programme -- callers must treat that as "no Curriculum Review templates
    are reachable for this learner right now", not fall back to any
    hard-coded schedule.
    """
    name = clean_text(programme_name)
    if not name:
        return None
    # A learner row carries the programme's *display* name ("Final Test"), while
    # programme_config_by_identifier matches ids and slugs -- so the slug form is
    # tried too, otherwise every learner looks like they are on no Curriculum
    # programme at all and no Review ever reaches their calendar.
    config = programme_config_by_identifier(name) or programme_config_by_identifier(curriculum_slugify(name))
    if not config:
        return None
    return programme_config_id(config) or None


def resolve_curriculum_review_occurrences(
    *,
    programme_id: str | None,
    learner_id: int,
    learner_status: str | None,
    learner_start_date: date,
    window_start: date,
    window_end: date | None,
    template_cache: dict[str, list[dict]],
    learner_scope: dict | None = None,
    learner_review_window_end: date | None = None,
    gateway_window: review_application_learner_occurrences.GatewayReviewWindow | None = None,
) -> list[dict]:
    """RAW occurrences of every enabled Review template on this learner's
    programme -- or [] if the programme has none configured, they are all
    disabled, or the learner is not currently eligible for any of them.

    There is deliberately no list of Review types here: Coach asks Curriculum
    what this learner's programme produces and renders whatever comes back.
    See curriculum_api.review_instances for the engine itself.
    """
    if not programme_id:
        return []
    try:
        return review_application_learner_occurrences.resolve_programme_review_occurrences(
            programme_id,
            learner_id,
            learner_status,
            learner_start_date,
            window_start,
            window_end,
            template_cache=template_cache,
            learner_scope=learner_scope,
            learner_review_window_end=learner_review_window_end,
            gateway_window=gateway_window,
        )
    except Exception as exc:  # Curriculum being unreachable must not blank the calendar entirely.
        logger.warning("Could not resolve Curriculum reviews for programme %s: %s", programme_id, exc)
        return []


def resolve_review_display_title(event_type: str, review_template_id: str | None) -> str:
    """The live Curriculum Review name for a stored review_template_id, or the
    legacy fallback label for an old row that predates this linkage."""
    if review_template_id:
        template_row = review_infrastructure_template_rows.get_review_template_row(review_template_id, include_deleted=True)
        name = clean_text((template_row or {}).get("name"))
        if name:
            return name
    return EVENT_TYPE_FALLBACK_TITLES.get(clean_text(event_type).lower(), "Monthly Coaching")
