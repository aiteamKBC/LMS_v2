"""Link calendar bookings to review instances."""

from coach_api.models import CoachCalendarEvent
from config.performance import stage as performance_stage
from coach_api.shared.domain.values import clean_text
import curriculum_api.review_management.application.instance_creation as review_application_instance_creation
import curriculum_api.review_management.application.instance_lifecycle as review_application_instance_lifecycle
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import curriculum_api.review_management.infrastructure.template_rows as review_infrastructure_template_rows


class ReviewTemplateUnavailableError(Exception):
    """Raised when a review-driven calendar event cannot be linked to its
    Curriculum review template at the moment it is FIRST scheduled. Callers
    must refuse to leave the event scheduled rather than persist an unlinked
    mcr/progress-review/review row -- see coach_timetable_schedule_event and
    learner_api.calendar.learner_calendar_book's generated-slot branch, which
    both check this before flipping status to scheduled. Rescheduling an
    already-linked row never triggers this: its template is not re-resolved.
    """


class LegacyReviewReconciliationRequiredError(ReviewTemplateUnavailableError):
    code = "LEGACY_REVIEW_RECONCILIATION_REQUIRED"


def require_review_template_for_first_linkage(review_template_id: str) -> dict:
    """Look up the Review Engine template a review-driven event is about to
    be linked to for the first time. Raises ReviewTemplateUnavailableError
    instead of returning falsy so a missing/deleted template can never be
    silently swallowed into a scheduled-but-unlinked row."""
    template_row = review_infrastructure_template_rows.get_review_template_row(review_template_id)
    if not template_row:
        raise ReviewTemplateUnavailableError(
            "This review's configured template is no longer available. "
            "Ask your programme team to check the review configuration before scheduling it."
        )
    return template_row


@performance_stage('review_instance')
def ensure_review_instance_for_calendar_record(record: CoachCalendarEvent, base_event: dict) -> None:
    """Creates (idempotently) the durable curriculum.review_instances row for
    a Curriculum-driven occurrence the moment it is first scheduled, and
    links the two rows both ways. Scheduling/Teams/calendar state stays on
    CoachCalendarEvent, exactly as before -- this only adds the pointer back
    to the Review definition that produced the occurrence, it does not
    duplicate any scheduling data.

    Only ever called for FIRST-time linkage (record.review_instance_id not
    yet set) -- callers must not call this to "re-ensure" an already-linked
    row, since an already-linked instance must keep working even after its
    template is later archived/deleted.
    """
    if record.status != CoachCalendarEvent.STATUS_SCHEDULED:
        if record.status in {
            CoachCalendarEvent.STATUS_IN_PROGRESS,
            CoachCalendarEvent.STATUS_AWAITING_SIGNATURE,
            CoachCalendarEvent.STATUS_COMPLETED,
        }:
            raise LegacyReviewReconciliationRequiredError(
                "LEGACY_REVIEW_RECONCILIATION_REQUIRED: this historical review "
                "has already advanced and cannot be given a newly scheduled instance."
            )
        raise ReviewTemplateUnavailableError(
            "A Review Instance can only be linked when the calendar review is scheduled."
        )

    template_row = require_review_template_for_first_linkage(record.review_template_id)
    occurrence_source = (base_event or {}).get('occurrenceSource', review_domain_instance_rules.OCCURRENCE_SOURCE_GENERATED)
    is_manual = occurrence_source == review_domain_instance_rules.OCCURRENCE_SOURCE_MANUAL
    occurrence_ref = (base_event or {}).get('occurrenceRef') if is_manual else None
    instance = review_application_instance_creation.ensure_review_instance(
        template_row,
        learner_id=record.learner_profile_id,
        learner_kind='',
        programme_id=template_row.get('programme_id'),
        occurrence_number=None if is_manual else (record.occurrence_number or record.sequence),
        target_date=record.target_date,
        coach_email=record.owner_email,
        actor=record.owner_email or 'coach',
        occurrence_source=occurrence_source,
        occurrence_ref=occurrence_ref,
    )
    if not instance:
        # Defensive invariant: a Curriculum-driven event must never be left
        # at status=scheduled without a review_instance_id. This is enforced
        # here rather than as a DB constraint so historical unlinked rows and
        # non-Curriculum event types are unaffected.
        raise ReviewTemplateUnavailableError(
            "This review could not be linked to the Curriculum review engine. Please try scheduling it again."
        )
    record.review_instance_id = instance.get('id')
    record.save(update_fields=["review_instance_id", "review_template_id", "occurrence_number", "updated_at"])
    review_application_instance_lifecycle.link_calendar_event(instance.get('id'), record.pk, actor=record.owner_email or 'coach')
    # This runs at the moment the calendar row itself is actually booked (the
    # caller sets record.status = STATUS_SCHEDULED just before this, then
    # persists it) -- a real date/time now exists, so the linked review
    # instance can leave not-scheduled. Nothing before this point ever wrote
    # review_instances.status at all, so without this the instance would sit
    # at not-scheduled indefinitely and the scheduled -> in-progress
    # attendance transition (mark_review_instance_in_progress_from_attendance)
    # could never engage. Guarded/idempotent in the UPDATE itself.
    review_application_instance_lifecycle.mark_review_instance_scheduled(instance.get('id'), actor=record.owner_email or 'coach')


def _review_instance_calendar_record(instance_row):
    """The exact calendar event linked in both directions to this instance."""
    calendar_event_id = instance_row.get("calendar_event_id")
    if not calendar_event_id:
        return None
    return CoachCalendarEvent.objects.filter(
        pk=calendar_event_id,
        review_instance_id=instance_row.get("id"),
        learner_profile_id=instance_row.get("learner_id"),
        owner_email__iexact=instance_row.get("coach_email") or "",
    ).first()


def _review_learner_identity(learner):
    """Display identity from the linked learner profile, never route labels."""
    return {
        "learnerName": clean_text(getattr(learner, "full_name", None)) or clean_text(getattr(learner, "username", None)),
        "learnerEmail": clean_text(getattr(learner, "email", None)),
        "programme": clean_text(getattr(learner, "programme", None)),
        "programmeId": clean_text(getattr(learner, "programme_id", None)),
    }
