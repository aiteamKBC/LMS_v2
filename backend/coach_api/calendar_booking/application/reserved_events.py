"""Cancel or re-sync a reserved coach calendar event, including its Outlook/Teams copy."""

from coach_api.calendar_booking.application.reservations import LearnerCalendarConflict
from coach_api.calendar_booking.application.reservations import finalize_calendar_graph_sync
from coach_api.calendar_booking.domain.policy import CALENDAR_GRAPH_SYNC_FIELDS
from coach_api.calendar_booking.infrastructure.graph_events import delete_calendar_event_from_graph
from coach_api.calendar_booking.infrastructure.graph_events import sync_calendar_event_to_graph
from coach_api.meetings.domain.sync_status import TEAMS_SYNC_LINK_MISSING_MESSAGE
from coach_api.meetings.domain.sync_status import TEAMS_SYNC_TEMPORARY_MESSAGE
from coach_api.meetings.domain.sync_status import public_graph_sync_warning
from coach_api.models import CoachCalendarEvent
from coach_api.shared.domain.values import clean_email
from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.log import logger
from coach_api.timetable.infrastructure.calendar_records import calendar_record_has_launch_url
from config.performance import stage as performance_stage
from datetime import timedelta
from django.db import transaction
from django.utils import timezone
from uuid import uuid4
import curriculum_api.review_management.application.instance_lifecycle as review_application_instance_lifecycle
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import curriculum_api.review_management.infrastructure.instance_rows as review_infrastructure_instance_rows


def cancel_reserved_calendar_event(record: CoachCalendarEvent, *, release_version=None) -> tuple[CoachCalendarEvent, str]:
    """Cancel local booking state atomically, then reconcile Graph externally."""
    from coach_api import imported_meeting_ownership as meeting_ownership
    from coach_api.booking_reservations import booking_version
    from coach_api.reviews.domain.outlook_occurrence import ORGANIZER_NOTICE, clear_link_marker, guest_booking
    try:
        ownership_active = meeting_ownership.required_for_record(record)
        if ownership_active:
            meeting_ownership.require_activation_ready()
    except meeting_ownership.MeetingOwnershipError:
        raise LearnerCalendarConflict("This imported meeting needs ownership reconciliation before cancellation.") from None
    with transaction.atomic():
        current = CoachCalendarEvent.objects.select_for_update().get(pk=record.pk)
        if release_version is not None and (not release_version or booking_version(current) != release_version):
            raise LearnerCalendarConflict("The booking changed. Refresh the calendar before releasing it.")
        if release_version is None and guest_booking(current):
            raise LearnerCalendarConflict(ORGANIZER_NOTICE)
        if ownership_active:
            try:
                if not meeting_ownership.required_for_record(current):
                    raise meeting_ownership.MeetingOwnershipError('MEETING_OWNERSHIP_SOURCE_CONFLICT')
                meeting_ownership.require_cancel_owner(current)
            except meeting_ownership.MeetingOwnershipError:
                raise LearnerCalendarConflict("This imported meeting ownership changed. Reload before cancellation.") from None
        from coach_api.reconciliation_links import for_calendar
        if for_calendar(current):
            raise LearnerCalendarConflict(
                "This booking is reconciled to an Aptem Review. Its association must be reviewed before cancellation."
            )
        instance = None
        if clean_text(current.review_instance_id):
            instance = review_infrastructure_instance_rows.get_review_instance(
                current.review_instance_id, for_update=True,
            )
            if (
                not instance
                or instance.get("calendar_event_id") != current.pk
                or instance.get("learner_id") != current.learner_profile_id
                or clean_text(instance.get("review_template_id"))
                != clean_text(current.review_template_id)
                or clean_email(instance.get("coach_email"))
                != clean_email(current.owner_email)
            ):
                raise LearnerCalendarConflict(
                    "This booking's review link is inconsistent. Please contact support."
                )
            if instance.get("status") in {
                review_domain_instance_rules.STATUS_IN_PROGRESS,
                review_domain_instance_rules.STATUS_AWAITING_SIGNATURE,
                review_domain_instance_rules.STATUS_COMPLETED,
            }:
                raise LearnerCalendarConflict(
                    "A review that has started, been submitted or completed cannot be cancelled."
                )
            if instance.get("status") not in {
                review_domain_instance_rules.STATUS_SCHEDULED,
                review_domain_instance_rules.STATUS_NOT_SCHEDULED,
            }:
                raise LearnerCalendarConflict(
                    "This review cannot be cancelled from its current status."
                )
        elif (
            current.event_type in {"mcr", "progress-review", "review"}
            and current.status in {
                CoachCalendarEvent.STATUS_IN_PROGRESS,
                CoachCalendarEvent.STATUS_AWAITING_SIGNATURE,
                CoachCalendarEvent.STATUS_COMPLETED,
            }
        ):
            raise LearnerCalendarConflict(
                "LEGACY_REVIEW_RECONCILIATION_REQUIRED: this historical review "
                "cannot be cancelled without an authoritative Review Instance."
            )

        # The additional advanced-state protection is for Review lifecycle
        # rows only.  Catch-up and other non-Review sessions retain their
        # historical cancellation semantics.
        if (
            (instance or current.event_type in {"mcr", "progress-review", "review"})
            and current.status in {
                CoachCalendarEvent.STATUS_IN_PROGRESS,
                CoachCalendarEvent.STATUS_AWAITING_SIGNATURE,
                CoachCalendarEvent.STATUS_COMPLETED,
            }
        ):
            raise LearnerCalendarConflict(
                "A review that has started, been submitted or completed cannot be cancelled."
            )

        if instance:
            transitioned = review_application_instance_lifecycle.mark_review_instance_not_scheduled(
                instance["id"],
                calendar_event_id=current.pk,
                learner_id=current.learner_profile_id,
                review_template_id=current.review_template_id,
                coach_email=current.owner_email,
                actor=current.owner_email or "calendar-cancel",
            )
            if not transitioned:
                raise LearnerCalendarConflict(
                    "The review status changed. Reload it before cancelling."
                )

        if release_version is not None:
            from types import SimpleNamespace
            from coach_api.review_rescheduling import archive_booking
            archive_booking(current, SimpleNamespace(scheduled_date=None, scheduled_time=None, duration_minutes=0),
                          retain_provider=True)
            if ownership_active:
                meeting_ownership.retire_after_cancel(current)
            current.graph_event_id = current.graph_immutable_event_id = current.graph_organizer_email = ""
            current.meeting_link = current.graph_web_link = current.meeting_provider = ""
            # A future Graph create must not replay the old Outlook invitation.
            current.operation_id = uuid4()
            current.pending_previous_date = current.pending_previous_time = current.pending_previous_duration_minutes = None
            current.last_graph_sync_error = ""
            clear_link_marker(current)
        current.status = CoachCalendarEvent.STATUS_NOT_SCHEDULED
        current.scheduled_date = None
        current.scheduled_time = None
        current.sync_state = CoachCalendarEvent.SYNC_CANCELLED
        if release_version is not None:
            current.save()
            return current, ""
        current.save(update_fields=[
            "status", "scheduled_date", "scheduled_time", "sync_state", "updated_at",
        ])

    warning = delete_calendar_event_from_graph(current)
    with transaction.atomic():
        current = CoachCalendarEvent.objects.select_for_update().get(pk=record.pk)
        current.last_graph_sync_error = public_graph_sync_warning(warning)
        if warning:
            # Retain the external identifiers so an operator/retry can reconcile
            # the cancellation instead of silently losing the orphan's address.
            current.sync_state = CoachCalendarEvent.SYNC_RECONCILIATION
        else:
            if ownership_active:
                try:
                    meeting_ownership.retire_after_cancel(current)
                except meeting_ownership.MeetingOwnershipError:
                    raise LearnerCalendarConflict("The cancellation needs ownership reconciliation.") from None
            current.meeting_link = ""
            current.graph_web_link = ""
            current.graph_event_id = ""
            current.graph_immutable_event_id = ""
            current.graph_organizer_email = ""
            current.meeting_provider = ""
            current.sync_state = CoachCalendarEvent.SYNC_CANCELLED
            clear_link_marker(current)
        current.save()
    return current, warning


@performance_stage('calendar_sync')
def synchronize_reserved_calendar_event(
    record_id: int,
    base_event: dict,
) -> tuple[CoachCalendarEvent, str, bool]:
    """Claim and synchronise a durable operation without holding DB locks on I/O."""
    from coach_api import imported_meeting_ownership as meeting_ownership
    ownership_active = meeting_ownership.enabled_for(base_event)
    if ownership_active:
        # A missing migration or incomplete legacy inventory must fail before
        # POST/PATCH can create an external meeting or send an invitation.
        meeting_ownership.require_activation_ready()
    with transaction.atomic():
        record = CoachCalendarEvent.objects.select_for_update().get(pk=record_id)
        if record.sync_state == CoachCalendarEvent.SYNC_SYNCED:
            if ownership_active:
                meeting_ownership.require_synced_owner(record, base_event)
            return record, "", False
        syncing_is_fresh = (
            record.sync_state == CoachCalendarEvent.SYNC_SYNCING
            and record.last_sync_attempt_at
            and record.last_sync_attempt_at > timezone.now() - timedelta(minutes=5)
        )
        if syncing_is_fresh or record.sync_state in {
            CoachCalendarEvent.SYNC_RECONCILIATION,
            CoachCalendarEvent.SYNC_CANCELLED,
        }:
            return record, public_graph_sync_warning(record.last_graph_sync_error), False
        record.sync_state = CoachCalendarEvent.SYNC_SYNCING
        record.sync_attempt_count += 1
        record.last_sync_attempt_at = timezone.now()
        record.save(update_fields=["sync_state", "sync_attempt_count", "last_sync_attempt_at", "updated_at"])

    logger.info(
        "coach_calendar_graph_sync_started",
        extra={
            "event": "coach_calendar_graph_sync_started",
            "operation_id": str(record.operation_id),
            "graph_status": record.sync_state,
            "attempt_count": record.sync_attempt_count,
        },
    )
    existing_graph_event = bool(clean_text(record.graph_event_id))
    try:
        warning = sync_calendar_event_to_graph(record, base_event)
    except Exception:
        CoachCalendarEvent.objects.filter(pk=record.pk).update(
            sync_state=CoachCalendarEvent.SYNC_FAILED,
            last_graph_sync_error=TEAMS_SYNC_TEMPORARY_MESSAGE,
            updated_at=timezone.now(),
        )
        logger.exception(
            "coach_calendar_graph_sync_exception",
            extra={
                "event": "coach_calendar_graph_sync_exception",
                "operation_id": str(record.operation_id),
                "graph_status": CoachCalendarEvent.SYNC_FAILED,
                "attempt_count": record.sync_attempt_count,
            },
        )
        raise
    warning = public_graph_sync_warning(warning)
    if warning or not calendar_record_has_launch_url(record):
        warning = warning or TEAMS_SYNC_LINK_MISSING_MESSAGE
        record.sync_state = CoachCalendarEvent.SYNC_FAILED
        record.last_graph_sync_error = public_graph_sync_warning(warning)
        record.save(update_fields=CALENDAR_GRAPH_SYNC_FIELDS)
        logger.warning(
            "coach_calendar_graph_sync_failed",
            extra={
                "event": "coach_calendar_graph_sync_failed",
                "operation_id": str(record.operation_id),
                "graph_status": record.sync_state,
                "attempt_count": record.sync_attempt_count,
            },
        )
        return record, warning, True

    try:
        if ownership_active:
            # The strict Graph reads happen after POST/PATCH, outside DB locks.
            # The owner and synced calendar state publish in one transaction.
            target = meeting_ownership.resolve_verified_target(record)
            meeting_ownership.finalize_owned_booking(record, warning, base_event, target)
        else:
            finalize_calendar_graph_sync(record, warning)
    except Exception:
        logger.exception(
            "coach_calendar_graph_finalize_failed",
            extra={"event": "coach_calendar_graph_finalize_failed", "operation_id": str(record.operation_id)},
        )
        compensation_warning = delete_calendar_event_from_graph(record) if not existing_graph_event else ''
        recovery_state = (
            CoachCalendarEvent.SYNC_RECONCILIATION
            if compensation_warning
            else CoachCalendarEvent.SYNC_FAILED
        )
        recovery_error = compensation_warning or "Local finalization failed after Graph synchronization."
        keep_graph_event = existing_graph_event or bool(compensation_warning)
        try:
            CoachCalendarEvent.objects.filter(pk=record.pk).update(
                sync_state=recovery_state,
                last_graph_sync_error=public_graph_sync_warning(recovery_error),
                graph_event_id=record.graph_event_id if keep_graph_event else "",
                graph_organizer_email=record.graph_organizer_email if keep_graph_event else "",
                meeting_provider=record.meeting_provider if keep_graph_event else "",
                meeting_link=record.meeting_link if keep_graph_event else "",
                graph_web_link=record.graph_web_link if keep_graph_event else "",
                updated_at=timezone.now(),
            )
        except Exception:
            logger.exception(
                "coach_calendar_graph_recovery_record_failed",
                extra={"event": "coach_calendar_graph_recovery_record_failed", "operation_id": str(record.operation_id)},
            )
        raise

    if record.event_type in {"mcr", "progress-review"}:
        # A queue outage must not compensate/delete an already confirmed Graph meeting.
        # The coach worker also discovers committed bookings independently of this request.
        from coach_api.reviews.application.outlook_review_linking import register_lms_review_bookings

        def register_review():
            register_lms_review_bookings(record_id=record.pk)
        transaction.on_commit(register_review, robust=True)
    logger.info(
        "coach_calendar_graph_sync_completed",
        extra={
            "event": "coach_calendar_graph_sync_completed",
            "operation_id": str(record.operation_id),
            "graph_status": record.sync_state,
            "attempt_count": record.sync_attempt_count,
        },
    )
    return record, warning, True
