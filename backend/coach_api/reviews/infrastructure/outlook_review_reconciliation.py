"""Reconcile externally removed, unstarted coach Reviews before listing slots.

The ordinary Graph ID is retained for Teams and recording consumers. An
immutable ID, stored or safely translated from a legacy ID, is checked before
an Outlook 404 can release an LMS reservation. Unresolved identity keeps the
old slot reserved and flags it for review.
"""
from datetime import datetime, timedelta, timezone as utc_timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

from django.db import connections, transaction
from django.db.models import Q
from django.utils import timezone

from coach_api.graph_transport import GraphRequestError
from coach_api.imported_meeting_ownership import MeetingOwnershipError
from coach_api.models import CoachCalendarEvent, ImportedReviewInstance
from coach_api.review_sources import ReviewIdentityConflict
from coach_api.reviews.domain.outlook_occurrence import REVIEW_REQUIRED  # noqa: F401  (also re-exported)


class OutlookReconciliationUnavailable(RuntimeError):
    pass


def _same_booking(current, snapshot):
    return (
        current.graph_event_id == snapshot.graph_event_id
        and current.graph_immutable_event_id == snapshot.graph_immutable_event_id
        and current.owner_email == snapshot.owner_email
        and current.learner_id == snapshot.learner_id
        and current.event_type == snapshot.event_type
        and current.scheduled_date == snapshot.scheduled_date
        and current.scheduled_time == snapshot.scheduled_time
        and current.duration_minutes == snapshot.duration_minutes
        and getattr(current, "pending_previous_date", None) == getattr(snapshot, "pending_previous_date", None)
        and current.updated_at == snapshot.updated_at
        and current.status == CoachCalendarEvent.STATUS_SCHEDULED
        and current.sync_state in {CoachCalendarEvent.SYNC_SYNCED,
                                   CoachCalendarEvent.SYNC_RECONCILIATION}
        and (current.sync_state != CoachCalendarEvent.SYNC_RECONCILIATION
             or current.last_graph_sync_error == REVIEW_REQUIRED)
    )


def _mark_conflict(snapshot):
    with transaction.atomic():
        current = CoachCalendarEvent.objects.select_for_update().get(pk=snapshot.pk)
        if not _same_booking(current, snapshot):
            return False
        if (current.sync_state == CoachCalendarEvent.SYNC_RECONCILIATION
                and current.last_graph_sync_error == REVIEW_REQUIRED):
            return True
        current.sync_state = CoachCalendarEvent.SYNC_RECONCILIATION
        current.last_graph_sync_error = REVIEW_REQUIRED
        current.save(update_fields=["sync_state", "last_graph_sync_error", "updated_at"])
    return True


def _remember_immutable_id(snapshot, stable_id):
    with transaction.atomic():
        current = CoachCalendarEvent.objects.select_for_update().get(pk=snapshot.pk)
        if not _same_booking(current, snapshot):
            return
        changed = False
        if stable_id and stable_id != current.graph_event_id and stable_id != current.graph_immutable_event_id:
            current.graph_immutable_event_id = stable_id
            changed = True
        if current.last_graph_sync_error == REVIEW_REQUIRED:
            current.sync_state = CoachCalendarEvent.SYNC_SYNCED
            current.last_graph_sync_error = ""
            changed = True
        if changed:
            current.save(update_fields=["graph_immutable_event_id", "sync_state",
                                        "last_graph_sync_error", "updated_at"])


def _release_removed_review(snapshot):
    """Preserve review work/history and cancel only its verified booking."""
    from coach_api import imported_meeting_ownership as ownership
    from coach_api.reconciliation_links import for_calendar
    from coach_api.review_sources import booking_for_overlay
    from coach_api.review_reconciliation import read_source
    from coach_api.migrated_reviews import review_family, bookable_source_status
    from coach_api.calendar_booking.application.reservations import lock_learner_calendar
    from curriculum_api.review_management.infrastructure import instance_rows
    from curriculum_api.review_management.application import instance_lifecycle
    from curriculum_api.review_management.domain import instance_rules

    with transaction.atomic():
        lock_learner_calendar(snapshot.learner_id)
        current = CoachCalendarEvent.objects.select_for_update().get(pk=snapshot.pk)
        if not _same_booking(current, snapshot):
            return False
        if (current.event_type not in {"mcr", "progress-review"}
                or current.review_completed_at or current.manager_signed_at
                or datetime.combine(current.scheduled_date, current.scheduled_time,
                                    ZoneInfo("Europe/London")).astimezone(utc_timezone.utc)
                <= timezone.now()):
            raise ValueError("The Review is no longer eligible for automatic cancellation.")
        if for_calendar(current):
            raise ValueError("A reconciled Review needs association review.")
        if ownership.required_for_record(current):
            ownership.require_activation_ready()
            ownership.require_cancel_owner(current)
            has_owner = True
        else:
            has_owner = False

        if current.review_instance_id:
            instance = instance_rows.get_review_instance(current.review_instance_id, for_update=True)
            if (not instance or instance.get("status") != instance_rules.STATUS_SCHEDULED
                    or instance.get("calendar_event_id") != current.pk
                    or instance.get("learner_id") != current.learner_id
                    or instance.get("review_template_id") != current.review_template_id
                    or str(instance.get("coach_email") or "").strip().casefold()
                    != current.owner_email.strip().casefold()):
                raise ValueError("The Native Review link or lifecycle changed.")
            if not instance_lifecycle.mark_review_instance_not_scheduled(
                instance["id"], calendar_event_id=current.pk,
                learner_id=current.learner_id, review_template_id=current.review_template_id,
                coach_email=current.owner_email, actor="outlook-calendar-reconciliation",
            ):
                raise ValueError("The Native Review lifecycle changed.")
        elif current.event_key.startswith("imported-review:"):
            overlay = ImportedReviewInstance.objects.select_for_update().filter(
                owner_email__iexact=current.owner_email, event_key=current.event_key,
                learner_profile_id=current.learner_id,
            ).first()
            linked = booking_for_overlay(overlay, lock=True) if overlay else None
            if (not overlay or overlay.status not in {
                    ImportedReviewInstance.STATUS_SCHEDULED, ImportedReviewInstance.STATUS_IN_PROGRESS}
                    or overlay.completed_at or overlay.source_review_id is None
                    or not linked or linked.pk != current.pk):
                raise ValueError("The imported Review link or lifecycle changed.")
            if overlay.status == ImportedReviewInstance.STATUS_IN_PROGRESS:
                source = read_source(overlay.source_review_id, lock=True)
                if (source.get("learner_id") != current.learner_id
                        or f"imported-review:{source.get('aptem_review_id')}" != current.event_key
                        or review_family(source.get("review_type")) != "PSP"
                        or not bookable_source_status(source.get("status"))
                        or source.get("completed_date") or getattr(current, "pending_previous_date", None)):
                    raise ValueError("The Personal Support Plan lifecycle changed.")
                from coach_api.review_rescheduling import previous_bookings
                if previous_bookings(current):
                    raise ValueError("A Personal Support Plan with prior meeting history needs review.")
                # The plan and its answers stay In Progress; only the vanished
                # calendar appointment is released for a fresh Schedule.
            else:
                overlay.status = ImportedReviewInstance.STATUS_NOT_SCHEDULED
                overlay.save(update_fields=["status", "updated_at"])
        else:
            raise ValueError("The Review has no supported lifecycle link.")

        if has_owner:
            ownership.retire_after_cancel(current)
        current.status = CoachCalendarEvent.STATUS_NOT_SCHEDULED
        current.scheduled_date = None
        current.scheduled_time = None
        current.pending_previous_date = None
        current.pending_previous_time = None
        current.pending_previous_duration_minutes = None
        current.sync_state = CoachCalendarEvent.SYNC_CANCELLED
        current.last_graph_sync_error = ""
        current.graph_event_id = ""
        current.graph_immutable_event_id = ""
        current.graph_organizer_email = ""
        current.graph_web_link = ""
        from coach_api.reviews.domain.outlook_occurrence import clear_link_marker
        current.meeting_link = ""
        current.meeting_provider = ""
        current.save(update_fields=[
            "status", "scheduled_date", "scheduled_time", "pending_previous_date",
            "pending_previous_time", "pending_previous_duration_minutes", "sync_state",
            "last_graph_sync_error", "graph_event_id", "graph_immutable_event_id",
            "graph_organizer_email", "graph_web_link", "meeting_link",
            "meeting_provider", *clear_link_marker(current), "updated_at",
        ])
    return True


def _get_event(owner, event_id):
    from coach_api.shared.infrastructure.graph_client import microsoft_graph_request

    path = f"users/{quote(owner, safe='')}/events/{quote(event_id, safe='')}"
    try:
        event = microsoft_graph_request(
            "GET", path + "?$select=id,isCancelled,start,end",
            extra_headers={"Prefer": 'IdType="ImmutableId"'},
        )
        if not isinstance(event, dict) or not str(event.get("id") or "").strip():
            raise OutlookReconciliationUnavailable("Outlook returned an incomplete Review event.")
        return event
    except GraphRequestError as exc:
        if exc.status_code in {404, 410}:
            return None
        raise OutlookReconciliationUnavailable("Outlook could not confirm Review bookings. Retry.") from exc
    except (RuntimeError, TimeoutError) as exc:
        raise OutlookReconciliationUnavailable("Outlook could not confirm Review bookings. Retry.") from exc


def _in_scope_review(record):
    """Use the exact Aptem type; PSP keeps its own lifecycle on release."""
    if record.review_instance_id:
        return True
    if not record.event_key.startswith("imported-review:"):
        return False
    from coach_api.migrated_reviews import review_family

    aptem_id = record.event_key.removeprefix("imported-review:")
    with connections["default"].cursor() as cursor:
        cursor.execute(
            'SELECT review_type FROM "Learner".reviews '
            'WHERE learner_id=%s AND aptem_review_id=%s LIMIT 2',
            [record.learner_id, aptem_id],
        )
        rows = cursor.fetchall()
    return len(rows) == 1 and review_family(rows[0][0]) in {"MCM", "PR", "PR_SKILLS_RADAR", "PSP"}


def _event_matches_booking(event, record):
    from coach_api.booking_availability import _graph_instant

    try:
        start = datetime.combine(record.scheduled_date, record.scheduled_time,
                                 ZoneInfo("Europe/London")).astimezone(utc_timezone.utc)
        end = start + timedelta(minutes=record.duration_minutes)
        return (_graph_instant(event["start"]) == start
                and _graph_instant(event["end"]) == end)
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def reconcile_owner_day(owner_email, day, *, allowed_learner_ids):
    """Return counts; fail closed on missing identity, access or ambiguous state."""
    owner = owner_email.strip().casefold()
    today = timezone.now().astimezone(ZoneInfo("Europe/London")).date()
    if day < today:
        return {"released": 0, "releasedEventKeys": [], "needsReview": 0}
    candidates = list(CoachCalendarEvent.objects.filter(
        owner_email__iexact=owner, learner_profile_id__in=allowed_learner_ids,
        scheduled_date=day,
        event_type__in=["mcr", "progress-review"], status=CoachCalendarEvent.STATUS_SCHEDULED,
    ).filter(Q(sync_state=CoachCalendarEvent.SYNC_SYNCED)
             | Q(sync_state=CoachCalendarEvent.SYNC_RECONCILIATION,
                 last_graph_sync_error=REVIEW_REQUIRED)
    ).exclude(graph_event_id="").order_by("pk")[:101])
    if len(candidates) > 100:
        raise OutlookReconciliationUnavailable("Too many Review bookings to check at once.")
    released = needs_review = 0
    released_keys = []
    now = timezone.now().astimezone(utc_timezone.utc)
    for snapshot in candidates:
        if str(getattr(snapshot, 'idempotency_key', '') or '').startswith('outlook-review:'):
            # These are verified against the coach's calendar copy by the link worker,
            # including meetings organized by a Bookings mailbox.
            continue
        if not _in_scope_review(snapshot):
            continue
        start = datetime.combine(snapshot.scheduled_date, snapshot.scheduled_time,
                                 ZoneInfo("Europe/London")) if snapshot.scheduled_time else None
        if not start or start.astimezone(utc_timezone.utc) <= now:
            continue
        if (snapshot.graph_organizer_email or "").strip().casefold() != owner:
            needs_review += int(_mark_conflict(snapshot))
            continue
        event_id = snapshot.graph_immutable_event_id or snapshot.graph_event_id
        event = _get_event(owner, event_id)
        if event is None and snapshot.graph_immutable_event_id:
            # A second read of the regular ID catches inconsistent IDs before
            # releasing the local booking. That case needs human review.
            regular_event = _get_event(owner, snapshot.graph_event_id)
            if regular_event is not None:
                if regular_event.get("isCancelled"):
                    event = regular_event
                else:
                    needs_review += int(_mark_conflict(snapshot))
                    continue
        elif event is None:
            # A legacy regular ID may have changed on a calendar move. Only a
            # second 404 through its translated immutable ID proves absence.
            from coach_api.calendar_booking.infrastructure.graph_events import translate_outlook_event_id
            try:
                stable_id = translate_outlook_event_id(
                    owner, snapshot.graph_event_id, "restId", "restImmutableEntryId")
                event = _get_event(owner, stable_id)
            except (RuntimeError, TimeoutError, OutlookReconciliationUnavailable):
                needs_review += int(_mark_conflict(snapshot))
                continue
        if event is not None and not event.get("isCancelled"):
            if _event_matches_booking(event, snapshot):
                _remember_immutable_id(snapshot, str(event.get("id") or "").strip())
            else:
                needs_review += int(_mark_conflict(snapshot))
            continue
        try:
            if _release_removed_review(snapshot):
                released += 1
                released_keys.append(snapshot.event_key)
        except (ValueError, RuntimeError, MeetingOwnershipError, ReviewIdentityConflict):
            needs_review += int(_mark_conflict(snapshot))
    return {"released": released, "releasedEventKeys": released_keys,
            "needsReview": needs_review}
