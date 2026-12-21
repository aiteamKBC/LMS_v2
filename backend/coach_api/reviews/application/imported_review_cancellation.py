"""Cancel an imported Review appointment without changing its form lifecycle."""
from types import SimpleNamespace
from urllib.parse import quote

from django.db import transaction

from coach_api.graph_transport import GraphRequestError
from coach_api.models import CoachCalendarEvent, ImportedReviewInstance
from coach_api.review_sources import ReviewIdentityConflict, booking_for_imported_review


class ImportedMeetingCancelConflict(ValueError):
    pass


def _delete_verified_outlook_event(record):
    """Use an immutable ID so a moved regular ID cannot produce a false 404."""
    from coach_api.calendar_booking.infrastructure.graph_events import translate_outlook_event_id
    from coach_api.shared.domain.values import clean_text
    from coach_api.shared.infrastructure.graph_client import has_graph_credentials, microsoft_graph_request

    if not has_graph_credentials():
        raise ImportedMeetingCancelConflict("Outlook is unavailable. The LMS booking was kept.")
    mailbox = clean_text(record.graph_organizer_email) or clean_text(record.owner_email)
    if not mailbox or not record.graph_event_id:
        raise ImportedMeetingCancelConflict("The Outlook meeting identity is incomplete. The LMS booking was kept.")
    stable_id = clean_text(record.graph_immutable_event_id)
    if not stable_id:
        try:
            stable_id = translate_outlook_event_id(
                mailbox, record.graph_event_id, "restId", "restImmutableEntryId",
            )
        except (RuntimeError, TimeoutError) as exc:
            raise ImportedMeetingCancelConflict(
                "The Outlook meeting identity could not be verified. The LMS booking was kept."
            ) from exc
    path = f"users/{quote(mailbox, safe='')}/events/{quote(stable_id, safe='')}"
    try:
        microsoft_graph_request("DELETE", path,
                                  extra_headers={"Prefer": 'IdType="ImmutableId"'})
    except GraphRequestError as exc:
        if exc.status_code in {404, 410}:
            return
        raise ImportedMeetingCancelConflict(
            "Outlook could not cancel the meeting. The LMS booking was kept; retry."
        ) from exc
    except (RuntimeError, TimeoutError) as exc:
        raise ImportedMeetingCancelConflict(
            "Outlook could not confirm cancellation. The LMS booking was kept; retry."
        ) from exc


def cancel(owner_email, event_key, *, release_version=None, expected_learner_id=None):
    """Cancel the invitation, or release only the version explicitly selected in the LMS.

    The learner, calendar, and overlay locks match the booking/reschedule order.
    A failed or uncertain Graph call rolls back the local release. A later retry
    is safe when Graph returns 404 for the immutable event identity.
    """
    from coach_api.calendar_booking.application.reservations import (
        LearnerCalendarConflict,
        lock_learner_calendar,
    )
    from coach_api.caseload.infrastructure.profiles import fetch_caseload_dashboard_profiles
    from coach_api.meetings.infrastructure.stored_snapshots import stored_coach_meeting_snapshot
    from coach_api.reviews.application.definitions import _imported_review_definition
    from coach_api.reviews.domain.migrated_reviews import booking_event_type as migrated_booking_event_type
    from coach_api import imported_meeting_ownership as ownership
    from coach_api.migrated_reviews import review_family
    from coach_api.support.domain.personal_support_plan import is_personal_support_plan
    from coach_api.reconciliation_links import for_calendar
    from coach_api.review_rescheduling import archive_booking

    owner = owner_email.strip().casefold()
    definition = _imported_review_definition(owner, event_key)
    if not definition or definition.get("instance", {}).get("id") != event_key:
        raise ImportedMeetingCancelConflict("Imported review not found for this coach.")
    source = definition.get("historicalReview") or {}
    family = review_family(source.get("type"))
    if family not in {"MCM", "PR", "PR_SKILLS_RADAR", "PSP"}:
        raise ImportedMeetingCancelConflict("This imported review has no supported meeting.")
    learner_id = definition["instance"]["learnerId"]
    if expected_learner_id is not None and str(learner_id) != str(expected_learner_id):
        raise ImportedMeetingCancelConflict("The learner association changed. Refresh the calendar.")
    learner = next((row for row in fetch_caseload_dashboard_profiles(owner)
                    if int(getattr(row, "id", 0) or 0) == learner_id), None)
    if learner is None:
        raise ImportedMeetingCancelConflict("The learner is no longer assigned to this coach.")

    try:
        with transaction.atomic():
            lock_learner_calendar(learner_id)
            record = booking_for_imported_review(learner, source, lock=True)
            from coach_api.reviews.domain.outlook_occurrence import clear_link_marker, guest_booking, ORGANIZER_NOTICE
            if release_version is None and guest_booking(record):
                raise ImportedMeetingCancelConflict(ORGANIZER_NOTICE)
            allowed_ids = {learner_id}
            if str(getattr(learner, "enrolment_id", "") or "").isdigit():
                allowed_ids.add(int(learner.enrolment_id))
            if (not record or record.owner_email.strip().casefold() != owner
                    or record.learner_id not in allowed_ids):
                raise ImportedMeetingCancelConflict("The imported meeting association changed. Reload it.")
            expected_type = "progress-review" if is_personal_support_plan(source.get("type")) else migrated_booking_event_type(family)
            if record.event_type != expected_type or record.review_instance_id or record.review_template_id or for_calendar(record):
                raise ImportedMeetingCancelConflict("This meeting has a conflicting Review association.")
            if release_version is not None:
                from coach_api.booking_reservations import booking_version
                if not release_version or release_version != booking_version(record):
                    raise ImportedMeetingCancelConflict("The booking changed. Refresh the calendar before releasing it.")
            if record.sync_state == CoachCalendarEvent.SYNC_CANCELLED and not record.scheduled_date:
                return record
            if release_version is None and (record.sync_state not in {CoachCalendarEvent.SYNC_SYNCED, CoachCalendarEvent.SYNC_FAILED}
                    or not record.graph_event_id or not record.scheduled_date or not record.scheduled_time):
                raise ImportedMeetingCancelConflict("This meeting is not confirmed in Outlook. Reload or reconcile it first.")
            overlay = ImportedReviewInstance.objects.select_for_update().filter(
                owner_email__iexact=owner, event_key=event_key, learner_profile_id=learner_id,
            ).first()
            if overlay and str(overlay.source_review_id) != str(source.get("id")):
                raise ImportedMeetingCancelConflict("The imported Review source association changed.")
            if ownership.required_for_record(record):
                ownership.require_activation_ready()
                ownership.require_cancel_owner(record)
                has_ownership = True
            else:
                has_ownership = False

            # Keep the old provider and slot identity for historical resources.
            # Capture a resource manifest when the saved snapshot is available;
            # a new meeting with no saved resources still needs to be cancelable.
            snapshot = stored_coach_meeting_snapshot(record) if overlay and family != "PSP" else {}
            archive_overlay = overlay if (overlay and family != "PSP" and
                ((snapshot.get("storage") or {}).get("stored") or
                 (overlay.meeting_intelligence or {}).get("actualSession"))) else None
            archive_booking(record, SimpleNamespace(scheduled_date=None,
                scheduled_time=None, duration_minutes=0), overlay=archive_overlay, retain_provider=release_version is not None)
            if release_version is None:
                _delete_verified_outlook_event(record)
            if has_ownership:
                ownership.retire_after_cancel(record)
            if overlay and overlay.status == ImportedReviewInstance.STATUS_SCHEDULED:
                overlay.status = ImportedReviewInstance.STATUS_NOT_SCHEDULED
                overlay.save(update_fields=["status", "updated_at"])
            record.status = CoachCalendarEvent.STATUS_NOT_SCHEDULED
            record.scheduled_date = None
            record.scheduled_time = None
            record.pending_previous_date = None
            record.pending_previous_time = None
            record.pending_previous_duration_minutes = None
            record.sync_state = CoachCalendarEvent.SYNC_CANCELLED
            record.last_graph_sync_error = ""
            # Keep the former provider identity and links on the historical
            # row for saved attendance/media reads. SYNC_CANCELLED hides them
            # from active calendar payloads; a fresh booking rotates them.
            record.save(update_fields=[
                "status", "scheduled_date", "scheduled_time", "pending_previous_date",
                "pending_previous_time", "pending_previous_duration_minutes", "sync_state",
                "last_graph_sync_error", *clear_link_marker(record), "updated_at",
            ])
            return record
    except (ReviewIdentityConflict, ownership.MeetingOwnershipError) as exc:
        raise ImportedMeetingCancelConflict("This imported meeting needs association reconciliation.") from exc
    except LearnerCalendarConflict as exc:
        raise ImportedMeetingCancelConflict(
            "Saved meeting history could not be verified. The LMS booking was kept."
        ) from exc
