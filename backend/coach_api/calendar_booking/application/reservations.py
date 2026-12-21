"""Reserve coach calendar bookings without double-booking a learner."""

from coach_api.calendar_booking.domain.policy import CALENDAR_GRAPH_SYNC_FIELDS
from coach_api.caseload.infrastructure.profiles import learner_calendar_source_identity
from coach_api.meetings.domain.sync_status import public_graph_sync_warning
from coach_api.models import CoachCalendarEvent
from coach_api.models import CoachCalendarSequence
from coach_api.models import ImportedReviewInstance
from coach_api.reviews.application.instances import ensure_review_instance_for_calendar_record
from coach_api.shared.domain.values import clean_email
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_email
from coach_api.timetable.application.events import build_timetable_event_key
from coach_api.timetable.domain.events import BOOKED_EVENT_TITLES
from coach_api.timetable.domain.events import TIMETABLE_DEFAULT_DURATION_MINUTES
from coach_api.timetable.infrastructure.calendar_records import imported_review_calendar_rows
from config.performance import stage as performance_stage
from coach_api.calendar_booking.infrastructure.curriculum_calendar import england_non_delivery_reason
from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta
from django.db import IntegrityError
from django.db import transaction
from django.db.models import Max
from django.db.models import Q
from learner_api.calendar_connections import booking_conflicts as personal_calendar_booking_conflicts
from learner_api.models import LearnerProfile
from types import SimpleNamespace
import curriculum_api.review_management.application.instance_lifecycle as review_application_instance_lifecycle
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import curriculum_api.review_management.infrastructure.instance_rows as review_infrastructure_instance_rows


def coach_learner_personal_calendar_conflicts(
    learner: LearnerProfile | SimpleNamespace,
    scheduled_date: date,
    scheduled_time: time,
    duration_minutes: int,
    timezone_offset_minutes: int = 0,
    *, exclude_record=None, business_time_zone=None,
) -> bool:
    identity = learner_calendar_source_identity(learner)
    if not identity:
        return False
    kind, source_id = identity
    exclusion = {} if exclude_record is None else {
        "exclude_scheduled_date": exclude_record.scheduled_date,
        "exclude_scheduled_time": exclude_record.scheduled_time,
        "exclude_duration_minutes": exclude_record.duration_minutes,
    }
    if business_time_zone:
        exclusion["business_time_zone"] = business_time_zone
    return personal_calendar_booking_conflicts(
        kind,
        source_id,
        scheduled_date,
        scheduled_time,
        duration_minutes,
        timezone_offset_minutes,
        **exclusion,
    )


def booking_request_matches_record(
    record: CoachCalendarEvent,
    *,
    learner_id: int,
    session_type: str,
    scheduled_date: date,
    scheduled_time: time,
    duration_minutes: int,
    notes: str,
) -> bool:
    return (
        record.learner_profile_id == learner_id
        and clean_text(record.event_type).lower() == session_type
        and record.scheduled_date == scheduled_date
        and record.scheduled_time == scheduled_time
        and record.duration_minutes == duration_minutes
        and clean_text(record.notes) == notes
    )


LEARNER_CALENDAR_LOCK_SCOPE = "__calendar_booking__"


class LearnerCalendarConflict(ValueError):
    def __init__(self, message: str, record: CoachCalendarEvent | None = None):
        super().__init__(message)
        self.record = record


class LearnerSessionAlreadyBooked(LearnerCalendarConflict):
    """The learner already has this session type in the requested week."""


@performance_stage('learner_lock')
def lock_learner_calendar(learner_id: int) -> None:
    """Serialize all booking types for one learner inside the current transaction."""
    CoachCalendarSequence.objects.select_for_update().get_or_create(
        learner_profile_id=learner_id,
        event_type=LEARNER_CALENDAR_LOCK_SCOPE,
        defaults={"last_sequence": 0},
    )


def ensure_coach_booking_available(owner_email, scheduled_date, scheduled_time, duration_minutes, *, exclude_record_id=None):
    from coach_api.booking_availability import lock_coach_calendar, ensure_coach_calendar_available
    lock_coach_calendar(owner_email)
    ensure_coach_calendar_available(owner_email, scheduled_date, scheduled_time, duration_minutes,
                                    exclude_record_id=exclude_record_id)


def find_learner_calendar_conflict(
    *,
    learner_id: int,
    learner_email: str,
    scheduled_date: date,
    scheduled_time: time,
    duration_minutes: int,
    exclude_record_id: int | None = None,
) -> CoachCalendarEvent | None:
    """Return an existing LMS session whose local time overlaps this slot."""
    from coach_api.booking_reservations import OCCUPANCY_FIELDS, calendar_record_occupies_slot, occupied_calendar_slots
    requested_start = datetime.combine(scheduled_date, scheduled_time)
    requested_end = requested_start + timedelta(minutes=duration_minutes)
    identity = Q(learner_profile_id=learner_id)
    normalized_email = normalize_email(learner_email)
    if normalized_email:
        # Email keeps the check effective when a historical source used a
        # different numeric identity from the canonical learner profile.
        identity |= Q(learner_email__iexact=normalized_email)

    candidates = CoachCalendarEvent.objects.filter(identity).filter(
        Q(scheduled_date__range=(scheduled_date - timedelta(days=1), requested_end.date()),
          scheduled_time__isnull=False)
        | Q(pending_previous_date__range=(scheduled_date - timedelta(days=1), requested_end.date()),
            pending_previous_time__isnull=False)
    )
    if exclude_record_id is not None:
        candidates = candidates.exclude(pk=exclude_record_id)

    for existing in candidates.only(
        "id", "sequence", *OCCUPANCY_FIELDS
    ):
        if not calendar_record_occupies_slot(existing):
            continue
        for slot_day, slot_time, slot_duration in occupied_calendar_slots(existing):
            existing_start = datetime.combine(slot_day, slot_time)
            existing_end = existing_start + timedelta(
                minutes=slot_duration or TIMETABLE_DEFAULT_DURATION_MINUTES
            )
            if requested_start < existing_end and requested_end > existing_start:
                return existing
    return None


def ensure_learner_calendar_available(
    *,
    learner_id: int,
    learner_email: str,
    scheduled_date: date,
    scheduled_time: time,
    duration_minutes: int,
    exclude_record_id: int | None = None,
) -> None:
    existing = find_learner_calendar_conflict(
        learner_id=learner_id,
        learner_email=learner_email,
        scheduled_date=scheduled_date,
        scheduled_time=scheduled_time,
        duration_minutes=duration_minutes,
        exclude_record_id=exclude_record_id,
    )
    if existing is not None:
        raise LearnerCalendarConflict(
            f"That time overlaps {calendar_record_label(existing)}, booked for "
            f"{calendar_record_slot(existing)}. Would you like to reschedule that session instead?",
            existing,
        )


def find_learner_same_session_in_week(
    *,
    learner_id: int,
    learner_email: str,
    session_type: str,
    scheduled_date: date,
    exclude_record_id: int | None = None,
) -> CoachCalendarEvent | None:
    """Return this learner's active booking of the same type, Monday-Sunday."""
    week_start = scheduled_date - timedelta(days=scheduled_date.weekday())
    week_end = week_start + timedelta(days=6)
    identity = Q(learner_profile_id=learner_id)
    normalized_email = normalize_email(learner_email)
    if normalized_email:
        identity |= Q(learner_email__iexact=normalized_email)

    candidates = CoachCalendarEvent.objects.filter(
        identity,
        event_type__iexact=clean_text(session_type),
        status__in=(
            CoachCalendarEvent.STATUS_SCHEDULED,
            CoachCalendarEvent.STATUS_IN_PROGRESS,
            CoachCalendarEvent.STATUS_AWAITING_SIGNATURE,
        ),
    ).filter(
        Q(scheduled_date__range=(week_start, week_end), scheduled_time__isnull=False)
        | Q(pending_previous_date__range=(week_start, week_end),
            pending_previous_time__isnull=False)
    )
    if exclude_record_id is not None:
        candidates = candidates.exclude(pk=exclude_record_id)
    return candidates.order_by("scheduled_date", "scheduled_time", "pk").first()


def calendar_record_label(record: CoachCalendarEvent) -> str:
    title = BOOKED_EVENT_TITLES.get(clean_text(record.event_type).lower(), "Coaching Session")
    return f'“{title} {record.sequence}”' if record.sequence else f'“{title}”'


def calendar_record_slot(record: CoachCalendarEvent) -> str:
    scheduled_date = record.scheduled_date
    scheduled_time = record.scheduled_time
    if not scheduled_date:
        return "its current date"
    date_label = (
        f"{scheduled_date.strftime('%A')}, {scheduled_date.day} "
        f"{scheduled_date.strftime('%B %Y')}"
    )
    if not scheduled_time:
        return date_label
    return f"{date_label} at {scheduled_time.strftime('%H:%M')}"


def ensure_learner_session_not_booked_in_week(
    *,
    learner_id: int,
    learner_email: str,
    session_type: str,
    scheduled_date: date,
    exclude_record_id: int | None = None,
) -> None:
    existing = find_learner_same_session_in_week(
        learner_id=learner_id,
        learner_email=learner_email,
        session_type=session_type,
        scheduled_date=scheduled_date,
        exclude_record_id=exclude_record_id,
    )
    if existing is None:
        return
    raise LearnerSessionAlreadyBooked(
        f"You already have {calendar_record_label(existing)} booked for "
        f"{calendar_record_slot(existing)}. The same session type can only be booked once "
        f"in the same week. Would you like to reschedule it instead?",
        existing,
    )


def reserve_coach_calendar_booking(
    *,
    owner_email: str,
    owner_name: str,
    learner_id: int,
    learner_name: str,
    learner_email: str,
    session_type: str,
    scheduled_date: date,
    scheduled_time: time,
    duration_minutes: int,
    notes: str,
    idempotency_key: str,
    initial_status: str = CoachCalendarEvent.STATUS_SCHEDULED,
    local_mcm_review_id: int | str | None = None,
) -> tuple[CoachCalendarEvent, bool]:
    """Durably reserve one booking before any external call.

    ``CoachCalendarSequence`` is the stable row locked for the whole allocation.
    Its unique scope and the event constraints make this safe across processes,
    not merely threads in one Python worker.
    """

    owner_email = normalize_email(owner_email)
    session_type = clean_text(session_type).lower()
    non_delivery_reason = england_non_delivery_reason(scheduled_date)
    if non_delivery_reason:
        raise LearnerCalendarConflict(non_delivery_reason)
    if initial_status not in {CoachCalendarEvent.STATUS_SCHEDULED, CoachCalendarEvent.STATUS_NOT_SCHEDULED}:
        raise ValueError("Unsupported initial booking status.")

    def existing_replay() -> CoachCalendarEvent | None:
        return CoachCalendarEvent.objects.filter(
            owner_email=owner_email,
            idempotency_key=idempotency_key,
        ).first()

    existing = existing_replay()
    if existing:
        if not booking_request_matches_record(
            existing,
            learner_id=learner_id,
            session_type=session_type,
            scheduled_date=scheduled_date,
            scheduled_time=scheduled_time,
            duration_minutes=duration_minutes,
            notes=notes,
        ):
            raise ValueError("Idempotency-Key was already used for a different booking.")
        return existing, False

    try:
        with transaction.atomic():
            # One shared row per learner serializes bookings even when two
            # coaches submit different session types at the same instant.
            lock_learner_calendar(learner_id)
            if local_mcm_review_id is not None:
                from coach_api.local_mcm_bookings import local_mcm_event_key
                if session_type != "mcr":
                    raise LearnerCalendarConflict("Only an MCM can use this local review identity.")
                review_key = local_mcm_event_key(learner_id, local_mcm_review_id)
                matches = imported_review_calendar_rows(owner_email, review_key, lock=True)
                if len(matches) > 1:
                    raise LearnerCalendarConflict("Multiple bookings are linked to this review. Contact support before booking again.")
                if matches:
                    existing = matches[0]
                    from coach_api.reconciliation_links import for_calendar
                    reconciliation = for_calendar(existing)
                    if (normalize_email(existing.owner_email) != owner_email
                            or existing.learner_profile_id != learner_id or existing.event_type != "mcr"
                            or ((existing.review_template_id or existing.review_instance_id) and not reconciliation)
                            or existing.status != CoachCalendarEvent.STATUS_SCHEDULED):
                        raise LearnerCalendarConflict("This review already has an incompatible booking.")
                    if (existing.scheduled_date, existing.scheduled_time, existing.duration_minutes) != (
                            scheduled_date, scheduled_time, duration_minutes):
                        raise LearnerCalendarConflict("This review is already booked at another time. Open the existing booking to reschedule it.")
                    return existing, False
            # Recheck after entering the transaction. The unique constraint is
            # the final authority if another transaction is still uncommitted.
            existing = (
                CoachCalendarEvent.objects.select_for_update()
                .filter(owner_email=owner_email, idempotency_key=idempotency_key)
                .first()
            )
            if existing:
                if not booking_request_matches_record(
                    existing,
                    learner_id=learner_id,
                    session_type=session_type,
                    scheduled_date=scheduled_date,
                    scheduled_time=scheduled_time,
                    duration_minutes=duration_minutes,
                    notes=notes,
                ):
                    raise ValueError("Idempotency-Key was already used for a different booking.")
                return existing, False

            ensure_learner_session_not_booked_in_week(
                learner_id=learner_id,
                learner_email=learner_email,
                session_type=session_type,
                scheduled_date=scheduled_date,
            )
            ensure_learner_calendar_available(
                learner_id=learner_id,
                learner_email=learner_email,
                scheduled_date=scheduled_date,
                scheduled_time=scheduled_time,
                duration_minutes=duration_minutes,
            )
            ensure_coach_booking_available(owner_email, scheduled_date, scheduled_time, duration_minutes)

            current_max = (
                CoachCalendarEvent.objects.filter(
                    learner_profile_id=learner_id,
                    event_type=session_type,
                ).aggregate(max_seq=Max("sequence"))["max_seq"]
                or 0
            )
            counter, _ = CoachCalendarSequence.objects.select_for_update().get_or_create(
                learner_profile_id=learner_id,
                event_type=session_type,
                defaults={"last_sequence": current_max},
            )
            # Handles a counter introduced before a legacy/manual event import.
            counter.last_sequence = max(counter.last_sequence, current_max) + 1
            counter.save(update_fields=["last_sequence", "updated_at"])
            sequence = counter.last_sequence

            record = CoachCalendarEvent.objects.create(
                event_key=build_timetable_event_key(
                    learner_id, session_type, sequence, scheduled_date
                ),
                idempotency_key=idempotency_key,
                owner_email=owner_email,
                owner_name=owner_name,
                learner_profile_id=learner_id,
                learner_name=learner_name,
                learner_email=learner_email,
                event_type=session_type,
                sequence=sequence,
                target_date=scheduled_date,
                scheduled_date=scheduled_date,
                scheduled_time=scheduled_time,
                duration_minutes=duration_minutes,
                status=initial_status,
                sync_state=CoachCalendarEvent.SYNC_PENDING,
                notes=notes,
            )
            return record, True
    except IntegrityError:
        # A same-key concurrent transaction may have committed while this one
        # waited on the unique index. The failed transaction has rolled back its
        # counter increment, so returning the winner cannot create a sequence gap.
        existing = existing_replay()
        if existing and booking_request_matches_record(
            existing,
            learner_id=learner_id,
            session_type=session_type,
            scheduled_date=scheduled_date,
            scheduled_time=scheduled_time,
            duration_minutes=duration_minutes,
            notes=notes,
        ):
            return existing, False
        raise


@performance_stage('sync_finalize')
def finalize_calendar_graph_sync(record: CoachCalendarEvent, warning: str) -> None:
    record.sync_state = CoachCalendarEvent.SYNC_SYNCED
    record.last_graph_sync_error = public_graph_sync_warning(warning)
    # Graph I/O runs outside locks. A concurrent submission may have advanced
    # the review; never save stale lifecycle/answers/booking fields over it.
    record.save(update_fields=CALENDAR_GRAPH_SYNC_FIELDS)


class CalendarSyncInProgress(RuntimeError):
    pass


def sync_scheduled_review_instance(record: CoachCalendarEvent, *, coach_reschedule=False) -> CoachCalendarEvent:
    """Validate the booking link and advance only an unstarted review.

    Also used by unchanged reschedule requests, without touching Graph or its
    sync state. Both rows are read under lock, including on retry.
    """
    if not clean_text(record.review_instance_id):
        return record
    with transaction.atomic():
        record = CoachCalendarEvent.objects.select_for_update().get(pk=record.pk)
        from coach_api.reconciliation_links import require_schedulable
        if require_schedulable(record, **({'allow_started': True} if coach_reschedule else {})):
            return record
        instance = review_infrastructure_instance_rows.get_review_instance(record.review_instance_id, for_update=True)
        if (
            not instance
            or instance.get('calendar_event_id') != record.pk
            or instance.get('learner_id') != record.learner_profile_id
            or clean_email(instance.get('coach_email')) != clean_email(record.owner_email)
            or clean_text(instance.get('review_template_id')) != clean_text(record.review_template_id)
        ):
            raise LearnerCalendarConflict("This booking's review link is inconsistent. Please contact support.")
        if coach_reschedule and record.status == CoachCalendarEvent.STATUS_IN_PROGRESS:
            from coach_api.review_rescheduling import require_started_reschedule
            require_started_reschedule(record, instance.get('status'))
            return record
        if (
            record.status != CoachCalendarEvent.STATUS_SCHEDULED
            or instance.get('status') not in {
                review_domain_instance_rules.STATUS_NOT_SCHEDULED,
                review_domain_instance_rules.STATUS_SCHEDULED,
            }
        ):
            raise LearnerCalendarConflict("Only an unstarted review can be scheduled or rescheduled.")
        if record.scheduled_date is None or record.scheduled_time is None:
            raise LearnerCalendarConflict("A review booking must have a scheduled date and time.")
        if instance['status'] == review_domain_instance_rules.STATUS_NOT_SCHEDULED:
            updated = review_application_instance_lifecycle.mark_review_instance_scheduled(
                instance['id'], actor=record.owner_email or 'coach',
            )
            if not updated:
                raise LearnerCalendarConflict("The review status changed. Reload it before scheduling again.")
        return record


@performance_stage('booking_persist')
def persist_calendar_sync_reservation(
    candidate: CoachCalendarEvent, *, review_event: dict | None = None,
    coach_reschedule=False, expected_booking=None, overlay=None,
) -> CoachCalendarEvent:
    """Save booking inputs, review linkage and lifecycle before Graph I/O."""
    mutable_fields = (
        "owner_email",
        "owner_name",
        "learner_profile_id",
        "learner_name",
        "learner_email",
        "event_type",
        "sequence",
        "target_date",
        "scheduled_date",
        "scheduled_time",
        "duration_minutes",
        "pending_previous_date",
        "pending_previous_time",
        "pending_previous_duration_minutes",
        "status",
        "notes",
        # The Curriculum linkage travels with the scheduling inputs. It is set
        # on the candidate by both scheduling paths (coach_timetable_schedule
        # _event and learner_calendar_book) immediately before this call, and
        # leaving it out of the copy silently discarded it: the row reloaded
        # here is a fresh instance, so the assignment never reached the
        # database and ensure_review_instance_for_calendar_record then saw a
        # blank template id and created no review instance at all.
        "review_template_id",
        "occurrence_number",
    )
    if candidate.scheduled_date:
        non_delivery_reason = england_non_delivery_reason(candidate.scheduled_date)
        if non_delivery_reason:
            raise LearnerCalendarConflict(non_delivery_reason, candidate)
    with transaction.atomic():
        lock_learner_calendar(candidate.learner_profile_id)
        record = CoachCalendarEvent.objects.select_for_update().get(pk=candidate.pk)
        from coach_api.reviews.domain.outlook_occurrence import ORGANIZER_NOTICE, guest_booking
        if guest_booking(record):
            raise LearnerCalendarConflict(ORGANIZER_NOTICE)
        from coach_api.reconciliation_links import require_schedulable
        reconciliation = require_schedulable(record, **({'allow_started': True} if coach_reschedule else {}))
        if record.sync_state in {
            CoachCalendarEvent.SYNC_SYNCING,
            CoachCalendarEvent.SYNC_RECONCILIATION,
        }:
            raise CalendarSyncInProgress("Calendar event synchronization is already in progress.")
        rescheduling_started = coach_reschedule and record.status == CoachCalendarEvent.STATUS_IN_PROGRESS
        if rescheduling_started:
            from coach_api.review_rescheduling import require_started_reschedule, archive_booking
            if (record.owner_email.casefold() != candidate.owner_email.casefold()
                    or record.learner_profile_id != candidate.learner_profile_id
                    or record.event_type != candidate.event_type):
                raise LearnerCalendarConflict('The booking association changed. Reload the Review.')
            if overlay is not None:
                require_started_reschedule(record, overlay.status, overlay=overlay)
            else:
                if not record.review_instance_id:
                    raise LearnerCalendarConflict('A linked Review is required before rescheduling.')
                sync_scheduled_review_instance(record, coach_reschedule=True)
            current_slot = (record.scheduled_date, record.scheduled_time, record.duration_minutes)
            desired_slot = (candidate.scheduled_date, candidate.scheduled_time, candidate.duration_minutes)
            if expected_booking is None or current_slot not in (expected_booking, desired_slot):
                raise LearnerCalendarConflict('This booking changed. Reload before rescheduling.')
            archive_booking(record, candidate, overlay=overlay)
            candidate.status = record.status
        if not rescheduling_started and (record.review_instance_id or candidate.review_template_id) and record.status in {
            CoachCalendarEvent.STATUS_IN_PROGRESS,
            CoachCalendarEvent.STATUS_AWAITING_SIGNATURE,
            CoachCalendarEvent.STATUS_COMPLETED,
        }:
            raise LearnerCalendarConflict("Only an unstarted review can be scheduled or rescheduled.")
        if (
            candidate.scheduled_date
            and candidate.scheduled_time
            and candidate.status in {
                CoachCalendarEvent.STATUS_SCHEDULED,
                CoachCalendarEvent.STATUS_IN_PROGRESS,
                CoachCalendarEvent.STATUS_AWAITING_SIGNATURE,
            }
        ):
            if not clean_text(candidate.review_template_id):
                ensure_learner_session_not_booked_in_week(
                    learner_id=candidate.learner_profile_id,
                    learner_email=candidate.learner_email,
                    session_type=candidate.event_type,
                    scheduled_date=candidate.scheduled_date,
                    exclude_record_id=candidate.pk,
                )
            ensure_learner_calendar_available(
                learner_id=candidate.learner_profile_id,
                learner_email=candidate.learner_email,
                scheduled_date=candidate.scheduled_date,
                scheduled_time=candidate.scheduled_time,
                duration_minutes=candidate.duration_minutes,
                exclude_record_id=candidate.pk,
            )
            ensure_coach_booking_available(candidate.owner_email, candidate.scheduled_date, candidate.scheduled_time,
                                           candidate.duration_minutes, exclude_record_id=candidate.pk)
        for field in mutable_fields:
            if record.review_instance_id and field in {"review_template_id", "occurrence_number"}:
                continue
            if reconciliation and field in {"owner_email", "learner_profile_id", "event_type", "sequence", "target_date"}:
                continue
            setattr(record, field, getattr(candidate, field))
        record.sync_state = CoachCalendarEvent.SYNC_PENDING
        record.save(update_fields=[*mutable_fields, "sync_state", "updated_at"])
        if reconciliation or (review_event is not None and review_event.get("reviewSource") == "aptem"):
            return record
        if review_event is not None and record.review_template_id and not record.review_instance_id:
            ensure_review_instance_for_calendar_record(record, review_event)
        return sync_scheduled_review_instance(record, **({'coach_reschedule': True} if rescheduling_started else {}))


def _owned_migrated_overlay(owner_email, definition, *, lock=False, lock_calendar=False):
    if lock_calendar:
        # Status writers later lock/update the booking. Match reconciliation
        # and rescheduling: learner -> calendar -> overlay, never the reverse.
        if not lock:
            raise ValueError("Calendar locking requires an overlay lock.")
        owned = _owned_migrated_overlay(owner_email, definition)
        if owned is None:
            return None
        lock_learner_calendar(owned.learner_profile_id)
        from coach_api.review_sources import booking_for_overlay
        booking_for_overlay(owned, lock=True)
        # Re-read and revalidate below after acquiring the parent locks.
    query = ImportedReviewInstance.objects.filter(
        owner_email__iexact=owner_email.strip().casefold(),
        event_key=definition["instance"]["id"],
    )
    if lock:
        query = query.select_for_update()
    overlay = query.first()
    source = definition.get("historicalReview") or {}
    if not overlay or not isinstance(overlay.template_snapshot, dict) or not overlay.template_snapshot.get("sections"):
        return None
    if overlay.learner_profile_id != definition["instance"]["learnerId"] or overlay.source_review_id != int(source["id"]):
        return None
    if getattr(overlay, 'followup', None):
        from coach_api.review_followup import follows_booking
        from coach_api.review_sources import booking_for_overlay, ReviewIdentityConflict
        if not LearnerProfile.objects.filter(pk=overlay.learner_profile_id, coach_id=overlay.owner_coach_id).exists():
            return None
        try:
            if not follows_booking(overlay, booking_for_overlay(overlay)):
                return None
        except ReviewIdentityConflict:
            return None
    return overlay
