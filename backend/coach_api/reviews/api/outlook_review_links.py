"""Explicitly associate one Outlook occurrence with one planned LMS review."""
import re
from datetime import date, datetime, time, timedelta, timezone

from django.core import signing
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from coach_api.auth import attributed_write_view, authenticated_coach_email, coach_access_required, is_coach_view_as
from coach_api.models import CoachCalendarEvent
from coach_api.recordings_calendar import FAMILIES, _event_instant, load_coach_calendar
from coach_api.recordings_calendar_media import calendar_reference, event_context, read_reference
from coach_api.recordings_categories import category, lecture_occurrences
from coach_api.review_sources import ReviewCreationBlocked, ReviewIdentityConflict
# Rules, Graph reads and linking moved into their layers; callers may still import them from here.
from coach_api.reviews.domain.outlook_occurrence import (  # noqa: F401
    ORGANIZER_NOTICE, PREFIX, attendee_emails, clear_link_marker, guest_booking, linkable, occurrence_keys, organizer,
    teams_url)
from coach_api.reviews.infrastructure.outlook_occurrences import event_mailbox, read_occurrence  # noqa: F401
from coach_api.reviews.application.outlook_review_linking import (  # noqa: F401
    UK, _calendar_evidence_keys, assigned_profile, bookings_for_occurrence, check_outlook_review_slot,
    imported_move_overlay, invites_another_learner, learner_catchup_ids, link_review, lock_review_occurrence, log,
    refresh_booking, register_lms_review_bookings, review_booking_revision, slot, verify_linkable_occurrence)


@coach_access_required
@require_GET
def calendar_feed(request):
    from curriculum_api.recording_identities import microsoft_user
    from coach_api.recordings_jobs import ensure_jobs
    owner = authenticated_coach_email(request)
    try:
        first, last = (date.fromisoformat(request.GET.get(k, '')) for k in ('start', 'end'))
        if not 0 <= (last-first).days <= 30:
            raise ValueError()
        start = datetime.combine(first, time.min, UK).astimezone(timezone.utc)
        end = datetime.combine(last + timedelta(days=1), time.min, UK).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return JsonResponse({'detail': 'Choose a calendar range of up to 31 days.'}, status=400)
    try:
        events = load_coach_calendar(owner, start, end)
        lectures = lecture_occurrences(start, end)
        catchups = learner_catchup_ids(owner, events)
        ids = [event.get('id') for event in events]
        keys = [key for event in events for key in occurrence_keys(event)]
        evidence_keys = _calendar_evidence_keys(keys)
        rows = CoachCalendarEvent.objects.filter(owner_email__iexact=owner).filter(
            Q(graph_event_id__in=ids) | Q(idempotency_key__in=keys)
            | Q(scheduled_date__range=(first-timedelta(days=1), last))
        ).exclude(sync_state='cancelled').values('event_key', 'graph_event_id', 'idempotency_key',
                                               'meeting_link', 'scheduled_date', 'scheduled_time', 'duration_minutes',
                                               'pk', 'operation_id', 'event_type', 'status', 'graph_immutable_event_id',
                                               'graph_organizer_email', 'sync_state')
        by_id, by_key, by_slot = {}, {}, {}
        jobs = []
        mailbox = microsoft_user(owner)
        today = datetime.now(UK).date()
        for row in rows:
            by_id[row['graph_event_id']] = row
            by_key[row['idempotency_key']] = row
            if row['meeting_link']:
                by_slot.setdefault((row['meeting_link'], row['scheduled_date'], row['scheduled_time'], row['duration_minutes']), []).append(row)
            if (not getattr(request, 'coach_view_as', False) and row['event_type'] in ('mcr', 'progress-review')
                    and row['status'] == 'scheduled' and row['sync_state'] in ('synced', 'reconciliation')
                    and row['scheduled_date'] and row['scheduled_date'] >= today
                    and row['graph_organizer_email'].casefold() == mailbox.casefold() and row['graph_immutable_event_id']
                    and not (row['idempotency_key'] or '').startswith(PREFIX)):
                jobs.append(('review-link', {'record': row['pk'], 'operation': str(row['operation_id']), 'owner': owner,
                                             'mailbox': mailbox, 'existing': row['graph_immutable_event_id']}))
        result = []
        for event in events:
            context = event_context(owner, event)
            start_at = _event_instant(event['start']).astimezone(UK)
            end_at = _event_instant(event['end']).astimezone(UK)
            day, clock = start_at.date(), start_at.time()
            try:
                booking_slot = slot(event)
            except ValueError:
                booking_slot = None
            hidden = event.get('sensitivity', 'normal') != 'normal'
            keypair = occurrence_keys(event)
            evidence_linked = not hidden and evidence_keys is not None and bool(keypair and keypair[0] in evidence_keys)
            row = by_id.get(event['id']) or next((by_key[k] for k in keypair if k in by_key), None)
            matches = by_slot.get((teams_url(event), *booking_slot), []) if booking_slot else []
            if not row and len(matches) == 1:
                row = matches[0]
            kind, _ = category({'title': event.get('subject', '')}, event, lectures)
            display_kind = FAMILIES.get(row['event_type'], kind) if row else kind
            if row and row['event_type'] == 'catch-up':
                display_kind = 'CATCH_UP'
            elif not row and kind == 'OTHER' and event['id'] in catchups:
                display_kind = 'CATCH_UP'
            elif not row and kind in ('PR', 'MCM') and re.search(r'\breport\s+prep(?:aration)?\b', event.get('subject') or '', re.I):
                display_kind = 'OTHER'
            result.append({
                'id': event['id'], 'title': 'Busy' if hidden else event.get('subject') or 'Outlook meeting',
                'startsAt': context['start'], 'endsAt': context['end'], 'allDay': bool(event.get('isAllDay')),
                'day': day.isoformat(), 'clock': clock.strftime('%H:%M'),
                'endDay': end_at.date().isoformat(),
                'endClock': end_at.strftime('%H:%M'),
                'cancelled': bool(event.get('isCancelled')), 'category': display_kind if not hidden else 'OTHER',
                'eventKey': row['event_key'] if row else None,
                'organizerManaged': bool(row and (row['idempotency_key'] or '').startswith(PREFIX + 'guest:')),
                'meetingLink': '' if hidden else teams_url(event),
                'evidenceLinked': evidence_linked,
                'bookingLinkAllowed': evidence_keys is not None and booking_slot is not None,
                'reference': calendar_reference(context) if evidence_keys is not None and not evidence_linked and not row and not matches
                and kind != 'LECTURE' and linkable(event) else None,
            })
        if jobs:
            ensure_jobs(jobs, include_result=False, background=True)
        response = JsonResponse({'events': result, 'reviewBookingRevision': review_booking_revision(owner),
                                 'evidenceLinksAvailable': evidence_keys is not None})
        response['Cache-Control'] = 'private, no-store'
        return response
    except (RuntimeError, TimeoutError, ValueError, KeyError):
        return JsonResponse({'detail': 'Could not verify the Outlook calendar. Retry to load its meetings.'}, status=503)


@coach_access_required
@attributed_write_view
@require_POST
def link(request):
    from curriculum_api.recording_identities import microsoft_user
    from coach_api.booking_availability import CoachAvailabilityUnavailable
    from coach_api.calendar_booking.application.reservations import LearnerCalendarConflict
    from coach_api.reviews.application.instances import ReviewTemplateUnavailableError
    from coach_api.shared.api.requests import parse_json_body
    from coach_api.shared.api.validation import ObjectValidator, ValidationError
    from coach_api.imported_meeting_ownership import MeetingOwnershipError
    from coach_api.review_meeting_evidence import attach_evidence
    owner = authenticated_coach_email(request).strip().casefold()
    try:
        data = parse_json_body(request)
        validator = ObjectValidator(data)
        learner_id = validator.integer('learnerId', required=True, minimum=1)
        key = validator.text('reviewKey', required=True, max_length=255)
        token = validator.text('reference', required=True, max_length=8192)
        validator.check()
        purpose = data.get('purpose', 'booking')
        if purpose not in ('booking', 'evidence'):
            raise ValueError('Invalid meeting link purpose.')
        context = read_reference(token)
    except (ValidationError, signing.BadSignature, KeyError, ValueError, TypeError):
        return JsonResponse({'detail': 'Refresh the calendar and select a meeting and review.'}, status=400)
    if context['owner'] != owner:
        return JsonResponse({'detail': 'Meeting not found for this coach.'}, status=404)
    try:
        mailbox = microsoft_user(owner)
        event = read_occurrence(mailbox, context['event'])
        admin_id = request.coach_view_as_admin.id if is_coach_view_as(request) else None
        if purpose == 'evidence':
            attach_evidence(owner, learner_id, key, context, event, linked_by_admin_id=admin_id)
        else:
            link_review(owner, learner_id, key, context, event, mailbox, linked_by_admin_id=admin_id)
    except (ReviewIdentityConflict, IntegrityError, MeetingOwnershipError):
        return JsonResponse({'detail': 'The meeting association could not be confirmed. Refresh the timeline.'}, status=409)
    except (ValueError, LearnerCalendarConflict, ReviewCreationBlocked, ReviewTemplateUnavailableError) as exc:
        return JsonResponse({'detail': str(exc)}, status=409)
    except (CoachAvailabilityUnavailable, RuntimeError, TimeoutError):
        return JsonResponse({'detail': 'Outlook could not verify this meeting. Retry after refreshing.'}, status=503)
    return JsonResponse({'linked': True})


@coach_access_required
@require_POST
def manage_booking(request):
    """Release the selected LMS appointment, optionally relinking it in the same transaction."""
    from curriculum_api.recording_identities import microsoft_user
    from coach_api.calendar_booking.application.reservations import (
        LearnerCalendarConflict,
        lock_learner_calendar,
    )
    from coach_api.calendar_booking.application.reserved_events import cancel_reserved_calendar_event
    from coach_api.reviews.application.instances import ReviewTemplateUnavailableError
    from coach_api.shared.api.requests import parse_json_body
    from coach_api.shared.api.validation import ObjectValidator, ValidationError
    from coach_api.booking_availability import CoachAvailabilityUnavailable, lock_coach_calendar
    from coach_api.imported_meeting_ownership import MeetingOwnershipError
    from coach_api.imported_review_cancellation import cancel

    owner = authenticated_coach_email(request).strip().casefold()
    try:
        validator = ObjectValidator(parse_json_body(request))
        action = validator.text('action', required=True, choices={'release', 'replace'})
        learner_id = validator.integer('learnerId', required=True, minimum=1)
        key = validator.text('reviewKey', required=True, max_length=255)
        version = validator.text('bookingVersion', required=True, max_length=160)
        token = validator.text('reference', required=action == 'replace', max_length=8192)
        validator.check()
        context = read_reference(token) if action == 'replace' else None
    except (ValidationError, signing.BadSignature, KeyError, ValueError, TypeError):
        return JsonResponse({'detail': 'Refresh the calendar and select the booking again.'}, status=400)
    if context and context['owner'] != owner:
        return JsonResponse({'detail': 'Meeting not found for this coach.'}, status=404)
    try:
        if context:
            mailbox = microsoft_user(owner)
            event = read_occurrence(mailbox, context['event'])
            if not linkable(event):
                raise ValueError('Choose an available Outlook meeting.')
            checked_profile = assigned_profile(owner, learner_id, lock=False)
            check_outlook_review_slot(mailbox, event, checked_profile, *slot(event))
        with transaction.atomic():
            lock_learner_calendar(learner_id)
            lock_coach_calendar(owner)
            assigned_profile(owner, learner_id)
            if key.startswith('imported-review:'):
                record = cancel(owner, key, release_version=version, expected_learner_id=learner_id)
            else:
                record = CoachCalendarEvent.objects.select_for_update().filter(
                    event_key=key, owner_email__iexact=owner, learner_profile_id=learner_id,
                    event_type__in=('mcr', 'progress-review', 'review')).exclude(review_instance_id='').first()
                if not record or not record.review_template_id:
                    raise ValueError('This review booking could not be verified.')
                cancel_reserved_calendar_event(record, release_version=version)
            if context:
                if record.graph_event_id == context['event'] or record.graph_immutable_event_id == event['id']:
                    raise ValueError('Choose a different Outlook meeting to replace this booking.')
                link_review(owner, learner_id, key, context, event, mailbox, released_record=record,
                            checked_profile=checked_profile)
    except (ReviewIdentityConflict, IntegrityError, MeetingOwnershipError):
        return JsonResponse({'detail': 'The meeting association could not be verified. The original booking was kept.'}, status=409)
    except (ValueError, LearnerCalendarConflict, ReviewCreationBlocked, ReviewTemplateUnavailableError) as exc:
        return JsonResponse({'detail': str(exc)}, status=409)
    except (CoachAvailabilityUnavailable, TimeoutError, RuntimeError):
        return JsonResponse({'detail': 'Calendar verification failed. Refresh and retry.'}, status=503)
    return JsonResponse({'action': action})
