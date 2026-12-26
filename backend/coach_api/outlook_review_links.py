"""Explicitly associate one Outlook occurrence with one planned LMS review."""
import hashlib
import logging
import re
from contextlib import nullcontext
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import quote, urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.core import signing
from django.db import IntegrityError, OperationalError, ProgrammingError, connection, connections, transaction
from django.db.models import Max, Q
from django.db.models.functions import Lower, Trim
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from .auth import attributed_write_view, authenticated_coach_email, coach_access_required, is_coach_view_as
from .booking_hours import validate_review_interval
from .models import CoachCalendarEvent, ImportedReviewInstance, ReviewMeetingEvidenceLink
from .recordings_calendar import FAMILIES, _event_instant, load_coach_calendar
from .recordings_calendar_media import calendar_reference, event_context, read_reference
from .recordings_categories import category, lecture_occurrences
from .review_sources import (ReviewCreationBlocked, ReviewIdentityConflict, booking_for_imported_review,
                             imported_learner_identity, meeting_profile)

UK = ZoneInfo('Europe/London')
PREFIX = 'outlook-review:'
log = logging.getLogger(__name__)
ORGANIZER_NOTICE = 'This meeting is managed by its Outlook organizer. Change or cancel it in the original calendar.'


def clear_link_marker(record):
    """Free this occurrence when its booking is cancelled, preserving other request keys."""
    if str(getattr(record, 'idempotency_key', '') or '').startswith(PREFIX):
        record.idempotency_key = ''
        return ['idempotency_key']
    return []


def guest_booking(record):
    return bool(record and str(getattr(record, 'idempotency_key', '') or '').startswith(PREFIX + 'guest:'))


def event_mailbox(record, default):
    if guest_booking(record):
        from curriculum_api.recording_identities import microsoft_user
        return microsoft_user(record.owner_email)
    return default


def attendee_emails(event):
    invitees = {str((person.get('emailAddress') or {}).get('address') or '').strip().casefold()
               for person in event.get('attendees') or []}
    invitees.discard('')
    return invitees


def invites_another_learner(owner, learner_email, event):
    from learner_api.models import LearnerProfile
    invitees = attendee_emails(event)
    if not invitees or (learner_email or '').strip().casefold() in invitees:
        return False
    return (LearnerProfile.objects.using('default').filter(coach_email__iexact=owner, lifecycle_status='active')
            .annotate(invited_email=Lower(Trim('email'))).filter(invited_email__in=invitees).exists())


def learner_catchup_ids(owner, events):
    """Classify the calendar display only, using one caseload lookup per period."""
    from learner_api.models import LearnerProfile
    candidates = {event['id']: attendee_emails(event) for event in events
                  if event.get('sensitivity', 'normal') == 'normal'
                  and re.search(r'\bcatch[\s-]?up\b', event.get('subject') or '', re.I)}
    addresses = set().union(*candidates.values())
    if not addresses:
        return set()
    roster = set(LearnerProfile.objects.using('default').filter(coach_email__iexact=owner, lifecycle_status='active')
                 .annotate(invited_email=Lower(Trim('email'))).filter(invited_email__in=addresses)
                 .values_list('invited_email', flat=True))
    return {key for key, invited in candidates.items() if invited & roster}


def review_booking_revision(owner):
    latest = CoachCalendarEvent.objects.filter(owner_email__iexact=owner,
        event_type__in=('mcr', 'progress-review')).aggregate(latest=Max('updated_at'))['latest']
    return latest.astimezone(timezone.utc).isoformat(timespec='microseconds') if latest else ''


def register_lms_review_bookings(*, record_id=None, owner=None):
    """Register confirmed bookings in the same durable queue used by manually linked reviews."""
    from .recordings_jobs import ensure_jobs
    from .outlook_review_reconciliation import REVIEW_REQUIRED
    records = CoachCalendarEvent.objects.filter(
        Q(sync_state='synced') | Q(sync_state='reconciliation', last_graph_sync_error=REVIEW_REQUIRED),
        event_type__in=('mcr', 'progress-review'), status='scheduled',
        scheduled_date__gte=datetime.now(UK).date(), scheduled_time__isnull=False,
    ).exclude(graph_event_id='').exclude(graph_organizer_email='').exclude(idempotency_key__startswith=PREFIX)
    if record_id is not None:
        records = records.filter(pk=record_id)
    if owner:
        records = records.filter(owner_email__iexact=owner)
    # Keyset pages work with transaction-pooled connections, without a server-side cursor.
    last_pk = 0
    fields = ('pk', 'owner_email', 'operation_id', 'graph_organizer_email', 'graph_immutable_event_id', 'graph_event_id')
    while True:
        page = list(records.filter(pk__gt=last_pk).order_by('pk').values(*fields)[:200])
        jobs = []
        for row in page:
            coach = row['owner_email'].strip().casefold()
            mailbox = row['graph_organizer_email'].strip().casefold()
            if mailbox != coach:
                from curriculum_api.recording_identities import microsoft_user
                try:
                    verified_mailbox = microsoft_user(coach).casefold()
                except ValueError:
                    log.warning('Skipping review booking with an unverified coach mailbox (record %s)', row['pk'])
                    continue
                if mailbox != verified_mailbox:
                    continue
            identity = ({'existing': row['graph_immutable_event_id']} if row['graph_immutable_event_id']
                        else {'legacyEvent': row['graph_event_id']})
            jobs.append(('review-link', {'record': row['pk'], 'operation': str(row['operation_id']),
                                         'owner': coach, 'mailbox': mailbox, **identity}))
        if jobs:
            ensure_jobs(jobs, include_result=False, background=True)
        if len(page) < 200:
            return
        last_pk = page[-1]['pk']


def check_outlook_review_slot(mailbox, event, profile, day, clock, duration):
    from .views import england_non_delivery_reason
    from .booking_availability import ensure_coach_outlook_available
    from learner_api.calendar_connections import booking_conflicts
    from learner_api.models import EnrolmentUser

    validate_review_interval(day, clock, duration)
    reason = england_non_delivery_reason(day)
    if reason:
        raise ValueError(reason)
    ensure_coach_outlook_available(mailbox, day, clock, duration, immutable_event_id=event['id'])
    identity = imported_learner_identity(profile)
    if not identity['enrolmentId']:
        raise ValueError("The learner's calendar account could not be verified.")
    enrolment_id = int(identity['enrolmentId'])
    source = EnrolmentUser.all_learners.using('default').filter(
        pk=enrolment_id, coach_email__iexact=profile.coach_email).values_list('pk', 'learner_type').first()
    if source is None:
        raise ValueError("The learner's calendar account could not be verified.")
    learner_type = source[1] or 'apprenticeship'
    if learner_type not in ('apprenticeship', 'commercial'):
        raise ValueError("The learner's calendar account could not be verified.")
    if booking_conflicts(learner_type, enrolment_id, day, clock, duration,
                         outlook_uid=event['iCalUId']):
        raise ValueError("The learner has a conflicting calendar booking.")


def imported_move_overlay(record, profile):
    """Verify the Aptem source under lock, including bookings made before a form existed."""
    from learner_api.aptem_review_visibility import modern_review_state, ABSENT
    from learner_api.review_history import _normalise_status
    from .review_reconciliation import read_source
    from .migrated_reviews import initial_local_status

    if record.event_key.startswith('imported-review:'):
        with connection.cursor() as cursor:
            cursor.execute('SELECT id FROM "Learner".reviews WHERE learner_id=%s AND aptem_review_id=%s LIMIT 2',
                           [profile.pk, record.event_key.removeprefix('imported-review:')])
            ids = cursor.fetchall()
        if len(ids) != 1:
            raise ValueError('The Aptem review could not be identified.')
        source_id = ids[0][0]
    else:
        parts = (record.idempotency_key or '').split(':')
        if len(parts) != 6 or parts[0] != 'learner-book' or not parts[-1].isdigit():
            raise ValueError('The original review could not be identified.')
        source_id = int(parts[-1])
    source = read_source(source_id, lock=True)
    key = f"imported-review:{source['aptem_review_id']}"
    if (source['learner_id'] != profile.pk or source.get('completed_date') or modern_review_state(source) == ABSENT
            or not initial_local_status(_normalise_status(source['status']))
            or (record.event_key.startswith('imported-review:') and record.event_key != key)):
        raise ValueError('The Aptem review is no longer eligible for rescheduling.')
    overlays = list(ImportedReviewInstance.objects.select_for_update().filter(
        learner_profile_id=profile.pk).filter(Q(source_review_id=source_id) | Q(event_key=key))[:2])
    overlay = overlays[0] if overlays else None
    if overlay and (len(overlays) != 1 or overlay.event_key != key or overlay.source_review_id != source_id
                    or overlay.owner_email.casefold() != record.owner_email.casefold()
                    or overlay.status not in ('scheduled', 'not-scheduled') or overlay.completed_at or overlay.answers):
        raise ValueError('The imported review form has changed.')
    review = dict(id=source_id, aptemReviewId=source['aptem_review_id'], type=source['review_type'], status=source['status'])
    linked = booking_for_imported_review(profile, review, overlay, lock=True)
    if not linked or linked.pk != record.pk:
        raise ValueError('The imported review booking has changed.')
    return overlay


def refresh_booking(context, *, checked=None):
    """Recheck the same immutable occurrence, even after it moves outside its original week."""
    from . import graph_delivery, views as v
    from learner_api.models import LearnerProfile
    from .booking_availability import CoachAvailabilityUnavailable, lock_coach_calendar
    from . import imported_meeting_ownership as ownership
    from .migrated_session_scope import booking_fingerprint
    from .review_rescheduling import archive_booking
    from .graph_transport import GraphRequestError, UnresolvedOutlookIdentity
    from .outlook_review_reconciliation import _release_removed_review, _mark_conflict, REVIEW_REQUIRED
    query = CoachCalendarEvent.objects.filter(pk=context['record'], operation_id=context['operation'],
        owner_email__iexact=context['owner'], event_type__in=('mcr', 'progress-review'), status='scheduled')
    # An ordinary LMS booking already identifies the organizer's event. A manual
    # link may instead identify the coach's attendee copy in a Bookings meeting.
    legacy_id = context.get('legacyEvent')
    if legacy_id:
        query = query.filter(graph_organizer_email__iexact=context['mailbox'], graph_event_id=legacy_id,
                             graph_immutable_event_id='').exclude(idempotency_key__startswith=PREFIX)
    elif context.get('existing'):
        query = query.filter(graph_organizer_email__iexact=context['mailbox'],
                             graph_immutable_event_id=context['existing']).exclude(idempotency_key__startswith=PREFIX)
    else:
        query = query.filter(idempotency_key__startswith=PREFIX)
    snapshot = query.first()
    if not snapshot:
        return None
    recheck = graph_delivery.GRAPH_RECOVERY if graph_delivery.enabled() else 300
    profile_id = snapshot.learner_id
    if not snapshot.review_instance_id and (snapshot.idempotency_key or '').startswith('learner-book:'):
        try:
            profile = meeting_profile(snapshot)
        except ReviewIdentityConflict:
            _mark_conflict(snapshot)
            return recheck
        if not profile:
            return recheck
        profile_id = profile.pk
    assigned = LearnerProfile.objects.using('default').filter(
        pk=profile_id, coach_email__iexact=snapshot.owner_email, lifecycle_status='active')
    profile = assigned.first()
    if not profile:
        return recheck
    if snapshot.sync_state != 'synced' and not (snapshot.sync_state == 'reconciliation'
                                                and snapshot.last_graph_sync_error == REVIEW_REQUIRED):
        return recheck
    mailbox = context['mailbox']
    if legacy_id:
        # Establish the immutable identity before a missing event can ever release a slot.
        missing = False
        try:
            try:
                event = read_occurrence(mailbox, legacy_id)
            except GraphRequestError as exc:
                if exc.status_code not in (404, 410) or exc.retry_after:
                    raise
                missing = True
                event = None
            if event is None or event['id'] == legacy_id:
                stable_id = v.translate_outlook_event_id(mailbox, legacy_id, 'restId', 'restImmutableEntryId')
                event = read_occurrence(mailbox, stable_id)
                if event['id'] != stable_id:
                    raise ValueError('The immutable event identity could not be confirmed.')
        except (RuntimeError, ValueError, TimeoutError) as error:
            unchanged = _mark_conflict(snapshot)
            if (unchanged and missing and isinstance(error, UnresolvedOutlookIdentity) and graph_delivery.enabled()
                    and snapshot.sync_state == 'reconciliation' and snapshot.last_graph_sync_error == REVIEW_REQUIRED
                    and snapshot.scheduled_date and snapshot.scheduled_time):
                from .recordings_errors import MissingReviewOccurrence
                start = datetime.combine(snapshot.scheduled_date, snapshot.scheduled_time, UK)
                raise MissingReviewOccurrence(start) from error
            raise
        if (not linkable(event) or organizer(event) != mailbox or teams_url(event) != snapshot.meeting_link):
            _mark_conflict(snapshot)
            return recheck
        with transaction.atomic():
            if not query.filter(updated_at=snapshot.updated_at).update(graph_immutable_event_id=event['id']):
                return recheck
            register_lms_review_bookings(record_id=snapshot.pk)
        return None
    try:
        event = read_occurrence(mailbox, snapshot.graph_immutable_event_id)
    except GraphRequestError as exc:
        if exc.status_code not in (404, 410):
            raise
        try:
            event = read_occurrence(mailbox, snapshot.graph_event_id)
        except GraphRequestError as retry:
            if retry.status_code not in (404, 410):
                raise
            # A missing mailbox is not a cancelled meeting.
            calendar = v.microsoft_graph_request('GET', f"users/{quote(mailbox, safe='')}/calendar?$select=id")
            if not isinstance(calendar, dict) or not calendar.get('id'):
                raise RuntimeError('Outlook could not confirm access to the calendar.')
            event = None
    if event and (event.get('id') != snapshot.graph_immutable_event_id
                  or organizer(event) != snapshot.graph_organizer_email.casefold()
                  or (not context.get('existing') and snapshot.idempotency_key not in occurrence_keys(event))):
        _mark_conflict(snapshot)
        return recheck
    if event is None or event.get('isCancelled'):
        try:
            with transaction.atomic():
                v.lock_learner_calendar(profile_id)
                if not assigned.select_for_update().exists():
                    return recheck
                return None if _release_removed_review(snapshot) else recheck
        except (ValueError, ReviewIdentityConflict):
            _mark_conflict(snapshot)
            return recheck
    if (not linkable(event) or teams_url(event) != snapshot.meeting_link
            or invites_another_learner(snapshot.owner_email, snapshot.learner_email, event)):
        _mark_conflict(snapshot)
        return recheck
    try:
        day, clock, duration = slot(event)
        if (day, clock, duration) != (snapshot.scheduled_date, snapshot.scheduled_time, snapshot.duration_minutes):
            # Outlook permits overlaps. Check other occurrences outside the DB transaction.
            check_outlook_review_slot(mailbox, event, profile, day, clock, duration)
        with transaction.atomic():
            v.lock_learner_calendar(profile_id)
            lock_coach_calendar(snapshot.owner_email)
            locked_profile = assigned.select_for_update().first()
            if (not locked_profile or locked_profile.enrolment_id != profile.enrolment_id
                    or locked_profile.aptem_id != profile.aptem_id or locked_profile.learner_type != profile.learner_type):
                return recheck
            current = query.select_for_update().filter(updated_at=snapshot.updated_at).first()
            if not current:
                return recheck
            if (day, clock, duration) != (current.scheduled_date, current.scheduled_time, current.duration_minutes):
                if current.manager_signed_at or current.review_completed_at or current.review_responses:
                    raise ValueError('Review work has already started.')
                overlay = None
                if current.review_instance_id:
                    v.sync_scheduled_review_instance(current)
                else:
                    overlay = imported_move_overlay(current, locked_profile)
                v.ensure_coach_booking_available(current.owner_email, day, clock, duration, exclude_record_id=current.pk)
                v.ensure_learner_calendar_available(learner_id=profile_id, learner_email=current.learner_email,
                    scheduled_date=day, scheduled_time=clock, duration_minutes=duration, exclude_record_id=current.pk)
                owned = ownership.require_cancel_owner(current) if ownership.required_for_record(current) else None
                if owned and owned.booking_fingerprint != booking_fingerprint(current):
                    raise ValueError('The imported meeting association changed.')
                archive_booking(current, SimpleNamespace(scheduled_date=day, scheduled_time=clock, duration_minutes=duration),
                                overlay=overlay)
                current.scheduled_date, current.scheduled_time, current.duration_minutes = day, clock, duration
                if owned:
                    owned.booking_fingerprint = booking_fingerprint(current)
                    owned.save(update_fields=['booking_fingerprint'])
            elif current.sync_state == 'synced':
                now = datetime.now(timezone.utc)
                if _event_instant(event['end']) < now:
                    return 86400
                if checked is not None and event.get('changeKey') and context.get('existing'):
                    from curriculum_api.lecture_notifications import fingerprint
                    checked['version'] = fingerprint(event['changeKey'], current.updated_at.isoformat())
                return graph_delivery.link_delay(_event_instant(event['start']), now) if graph_delivery.enabled() else recheck
            if graph_delivery.enabled():
                recheck = graph_delivery.link_delay(_event_instant(event['start']), datetime.now(timezone.utc))
            current.sync_state, current.last_graph_sync_error = 'synced', ''
            current.save(update_fields=['scheduled_date','scheduled_time','duration_minutes','sync_state','last_graph_sync_error','updated_at'])
    except (ValueError, ownership.MeetingOwnershipError, ReviewIdentityConflict):
        _mark_conflict(snapshot)
    except (CoachAvailabilityUnavailable, RuntimeError, TimeoutError):
        _mark_conflict(snapshot)
        raise
    return recheck


def organizer(event):
    return str(((event.get('organizer') or {}).get('emailAddress') or {}).get('address') or '').strip().lower()


def occurrence_keys(event):
    uid = event.get('iCalUId')
    if not uid:
        return ()
    digest = hashlib.sha256(uid.encode()).hexdigest()
    return (PREFIX + 'owner:' + digest, PREFIX + 'guest:' + digest)


def teams_url(event):
    value = (event.get('onlineMeeting') or {}).get('joinUrl') or event.get('onlineMeetingUrl') or ''
    parsed = urlsplit(value)
    return value if parsed.scheme == 'https' and parsed.hostname in {
        'teams.microsoft.com', 'teams.cloud.microsoft', 'teams.live.com',
    } and not parsed.username and not parsed.password else ''


def linkable(event):
    return bool(not event.get('isCancelled') and not event.get('isAllDay')
                and event.get('sensitivity', 'normal') == 'normal' and organizer(event)
                and occurrence_keys(event) and teams_url(event))


def read_occurrence(mailbox, event_id):
    from .views import microsoft_graph_request
    path = f"users/{quote(mailbox, safe='')}/events/{quote(event_id, safe='')}"
    event = microsoft_graph_request('GET', path + '?$select=id,changeKey,iCalUId,subject,start,end,isCancelled,isAllDay,'
                                    'sensitivity,isOrganizer,organizer,attendees,onlineMeeting,onlineMeetingUrl,webLink',
                                    extra_headers={'Prefer': 'outlook.timezone="UTC", IdType="ImmutableId"'})
    if not isinstance(event, dict) or not event.get('id'):
        raise RuntimeError('Outlook returned an incomplete meeting.')
    return event


def slot(event):
    start, end = (_event_instant(event.get(key)) for key in ('start', 'end'))
    if not start or not end or end <= start or start.second or start.microsecond or (end-start).total_seconds() % 60:
        raise ValueError('Outlook did not return a valid meeting time.')
    local = start.astimezone(UK)
    if local.fold:
        raise ValueError('This meeting falls in a repeated hour that the LMS cannot schedule.')
    return local.date(), local.time(), int((end-start).total_seconds() // 60)


def verify_linkable_occurrence(context, event):
    start, end = (_event_instant(event.get(key)) for key in ('start', 'end'))
    if not linkable(event) or not event.get('id') or not start or not end or end <= start or (
            start.isoformat(), end.isoformat()) != (context['start'], context['end']):
        raise ValueError('This Outlook meeting changed or is unavailable. Refresh the calendar.')
    if category({}, event, lecture_occurrences(start, end))[0] == 'LECTURE':
        raise ValueError('This meeting belongs to a curriculum live session.')


def lock_review_occurrence(owner, learner_id, occurrence_key):
    from .booking_availability import lock_coach_calendar
    from .views import lock_learner_calendar

    lock_learner_calendar(learner_id)
    lock_coach_calendar(owner)
    if connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))', [occurrence_key])


def bookings_for_occurrence(owner, context, event, keys, booking_slot):
    matches = (Q(idempotency_key__in=keys)
               | Q(owner_email__iexact=owner, graph_event_id=context['event'])
               | Q(graph_immutable_event_id=event['id']))
    if booking_slot:
        day, clock, _ = booking_slot
        matches |= Q(meeting_link=teams_url(event), scheduled_date=day, scheduled_time=clock)
    return CoachCalendarEvent.objects.filter(matches).exclude(sync_state='cancelled')


def _calendar_evidence_keys(keys):
    if not keys:
        return set()
    links = ReviewMeetingEvidenceLink.objects.filter(occurrence_key__in=keys)
    db = connections[links.db]
    try:
        # Keep subsequent calendar queries usable if this read fails inside a transaction.
        scope = transaction.atomic(using=db.alias) if db.in_atomic_block else nullcontext()
        with scope:
            return set(links.values_list('occurrence_key', flat=True))
    except (ProgrammingError, OperationalError) as exc:
        cause = exc.__cause__
        if db.vendor == 'postgresql':
            missing_table = getattr(cause, 'sqlstate', None) == '42P01' and (
                getattr(getattr(cause, 'diag', None), 'message_primary', None)
                == 'relation "Coach.review_meeting_evidence" does not exist'
            )
        else:
            missing_table = db.vendor == 'sqlite' and str(exc) == (
                f'no such table: {ReviewMeetingEvidenceLink._meta.db_table}'
            )
        if not missing_table:
            raise
        log.warning('Outlook calendar evidence links unavailable: review_meeting_evidence table is missing.')
        return None


@coach_access_required
@require_GET
def calendar_feed(request):
    from curriculum_api.recording_identities import microsoft_user
    from .recordings_jobs import ensure_jobs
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


def assigned_profile(owner, learner_id, *, lock=True):
    from learner_api.models import LearnerProfile, EnrolmentUser
    profiles = LearnerProfile.objects.using('default')
    if lock:
        profiles = profiles.select_for_update()
    profile = profiles.filter(
        pk=learner_id, coach_email__iexact=owner, lifecycle_status='active').first()
    if not profile or (profile.enrolment_id and not EnrolmentUser.all_learners.using('default').filter(
            pk=profile.enrolment_id, coach_email__iexact=owner).exists()):
        raise ValueError('Choose an active learner assigned to your caseload.')
    return profile


def link_review(owner, learner_id, review_key, context, event, mailbox, *, linked_by_admin_id=None,
                released_record=None, checked_profile=None):
    from . import views as v, imported_meeting_ownership as ownership
    from .migrated_initialization import initialize_imported_review
    from .recordings_jobs import ensure_jobs
    verify_linkable_occurrence(context, event)
    day, clock, duration = slot(event)
    keys = occurrence_keys(event)
    key = keys[0] if event.get('isOrganizer', organizer(event) == mailbox.casefold()) else keys[1]
    if checked_profile is None:
        checked_profile = assigned_profile(owner, learner_id, lock=False)
        if CoachCalendarEvent.objects.filter(owner_email__iexact=owner, learner_profile_id=learner_id, event_key=review_key,
                idempotency_key=key, graph_immutable_event_id=event['id'], sync_state='synced').exists():
            return
        check_outlook_review_slot(mailbox, event, checked_profile, day, clock, duration)
    with transaction.atomic():
        lock_review_occurrence(owner, learner_id, keys[0])
        profile = assigned_profile(owner, learner_id)
        if (profile.enrolment_id != checked_profile.enrolment_id or profile.aptem_id != checked_profile.aptem_id
                or profile.learner_type != checked_profile.learner_type):
            raise ValueError('The learner account changed. Refresh the calendar.')
        if invites_another_learner(owner, profile.email, event):
            raise ValueError('The invitation names another learner on your caseload.')
        if ReviewMeetingEvidenceLink.objects.filter(occurrence_key=keys[0]).exists():
            raise ValueError('This Outlook meeting is already attached to a review as evidence.')
        same = bookings_for_occurrence(owner, context, event, keys, (day, clock, duration))
        if same.exists():
            if same.count() == 1 and same.filter(event_key=review_key, owner_email__iexact=owner,
                                                 learner_profile_id=learner_id, idempotency_key=key, sync_state='synced').exists():
                return
            raise ValueError('This Outlook meeting already belongs to another booking.')
        base, owner_name = v.find_generated_timetable_event(owner, review_key)
        from .personal_support_booking import is_personal_support_plan
        support_plan = bool(base and base.get('reviewSource') == 'aptem' and
                            is_personal_support_plan(base.get('importedReviewType')))
        # Aptem can supply a scheduled time before an LMS calendar booking exists.
        scheduled_imported_mcm = bool(
            base and review_key.startswith('imported-review:')
            and base.get('reviewSource') == 'aptem' and base.get('source') == 'mcr'
            and base.get('status') == 'scheduled'
            and not (base.get('meetingLink') or base.get('graphWebLink'))
        )
        if (not base or base.get('eventKey') != review_key or str(base.get('learnerId')) != str(learner_id)
                or base.get('source') not in ('mcr', 'progress-review')
                or (base.get('status') != 'not-scheduled' and not scheduled_imported_mcm
                    and not (support_plan and base.get('status') == 'in-progress'))
                or base.get('bookingReserved') or base.get('bookingOnly')):
            raise ValueError('Choose an unbooked MCM or progress review on this learner’s timeline.')
        overlay = None
        if review_key.startswith('imported-review:'):
            definition = v._imported_review_definition(owner, review_key)
            source = (definition or {}).get('historicalReview') or {}
            family = v.migrated_review_family(source.get('type'))
            if (not definition or family not in ('MCM', 'PR', 'PR_SKILLS_RADAR', 'PSP')
                    or (scheduled_imported_mcm and family != 'MCM')
                    or source.get('modernVisibility') == v.ABSENT or v.migrated_source_is_completed(source)):
                raise ValueError('This imported review is no longer available.')
            if not support_plan and definition.get('canInitialize'):
                initialize_imported_review(owner, definition)
                definition = v._imported_review_definition(owner, review_key)
                if not definition:
                    raise ValueError('The imported review changed. Refresh the timeline.')
            if support_plan:
                if not is_personal_support_plan(source.get('type')) or not (definition.get('booking') or {}).get('canBook'):
                    raise ValueError('This Personal Support Plan is no longer available for booking.')
                overlay = ImportedReviewInstance.objects.select_for_update().filter(
                    owner_email__iexact=owner, learner_profile_id=learner_id, event_key=review_key).first()
                if overlay and (str(overlay.source_review_id) != str(source.get('id')) or overlay.completed_at
                                or overlay.status not in ('not-scheduled', 'in-progress')):
                    raise ValueError('The Personal Support Plan association or status changed.')
            else:
                overlay = v._owned_migrated_overlay(owner, definition, lock=True)
                linkable_statuses = {'not-scheduled', 'scheduled'} if scheduled_imported_mcm else {'not-scheduled'}
                if (not overlay or definition.get('readOnly') or overlay.status not in linkable_statuses
                        or (scheduled_imported_mcm and overlay.completed_at)):
                    raise ValueError('An approved, unbooked review form is required.')
            record = booking_for_imported_review(profile, source, overlay, lock=True)
        else:
            if not released_record:
                v.require_native_review_creation(learner_id)
            if not base.get('reviewTemplateId'):
                raise ValueError('This review has no curriculum template.')
            record = CoachCalendarEvent.objects.select_for_update().filter(event_key=review_key).first()
        if released_record and (not record or record.pk != released_record.pk):
            raise ValueError('The original review association changed. Refresh the calendar.')
        if record and (record.event_key != review_key or record.owner_email.casefold() != owner or
                       record.learner_id != learner_id or record.status != 'not-scheduled' or record.scheduled_date or
                       record.sync_state not in ('pending', 'cancelled') or
                       (record.graph_event_id and record.sync_state != 'cancelled')):
            raise ValueError('This review already has a booking. Refresh the timeline.')
        v.ensure_coach_booking_available(owner, day, clock, duration, exclude_record_id=record.pk if record else None)
        v.ensure_learner_calendar_available(learner_id=learner_id, learner_email=profile.email, scheduled_date=day,
            scheduled_time=clock, duration_minutes=duration, exclude_record_id=record.pk if record else None)
        record = record or CoachCalendarEvent(event_key=review_key, owner_email=owner, learner_id=learner_id)
        record.operation_id = uuid4()
        record.idempotency_key, record.owner_name = key, owner_name
        record.learner_name, record.learner_email = profile.full_name, profile.email
        record.event_type, record.sequence = base['source'], int(base.get('sequence') or 1)
        record.target_date = v.parse_schedule_date(base.get('targetDate'))
        if not record.target_date:
            raise ValueError('The selected review has no planned date.')
        record.scheduled_date, record.scheduled_time, record.duration_minutes = day, clock, duration
        record.status = 'scheduled'
        guarded = ownership.enabled_for(base)
        record.sync_state = 'syncing' if guarded else 'synced'
        record.graph_event_id, record.graph_immutable_event_id = context['event'], event['id']
        record.graph_organizer_email = organizer(event)
        record.meeting_provider, record.meeting_link = 'Microsoft Teams', teams_url(event)
        record.graph_web_link = event.get('webLink') or ''
        record.last_graph_sync_error = ''
        if not overlay and not support_plan:
            record.review_template_id = base['reviewTemplateId']
            record.occurrence_number = base.get('occurrenceNumber')
        record.save()
        if guarded:
            ownership.require_activation_ready()
            ownership.finalize_owned_booking(record, '', base, ownership.resolve_verified_target(record))
        if overlay and overlay.status == 'not-scheduled':
            overlay.status = 'scheduled'
            overlay.save(update_fields=['status','updated_at'])
        elif not overlay and not support_plan:
            if not record.review_instance_id:
                v.ensure_review_instance_for_calendar_record(record, base)
            v.sync_scheduled_review_instance(record)
        operation = {'owner': owner, 'mailbox': mailbox, 'record': record.pk, 'operation': str(record.operation_id)}
        if linked_by_admin_id is not None:
            operation['linkedByAdminStaffId'] = linked_by_admin_id
        ensure_jobs([('review-link', operation)])


@coach_access_required
@attributed_write_view
@require_POST
def link(request):
    from curriculum_api.recording_identities import microsoft_user
    from .booking_availability import CoachAvailabilityUnavailable
    from . import views as v
    from .imported_meeting_ownership import MeetingOwnershipError
    from .review_meeting_evidence import attach_evidence
    owner = authenticated_coach_email(request).strip().casefold()
    try:
        data = v.parse_json_body(request)
        validator = v.ObjectValidator(data)
        learner_id = validator.integer('learnerId', required=True, minimum=1)
        key = validator.text('reviewKey', required=True, max_length=255)
        token = validator.text('reference', required=True, max_length=8192)
        validator.check()
        purpose = data.get('purpose', 'booking')
        if purpose not in ('booking', 'evidence'):
            raise ValueError('Invalid meeting link purpose.')
        context = read_reference(token)
    except (v.ValidationError, signing.BadSignature, KeyError, ValueError, TypeError):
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
    except (ValueError, v.LearnerCalendarConflict, ReviewCreationBlocked, v.ReviewTemplateUnavailableError) as exc:
        return JsonResponse({'detail': str(exc)}, status=409)
    except (CoachAvailabilityUnavailable, RuntimeError, TimeoutError):
        return JsonResponse({'detail': 'Outlook could not verify this meeting. Retry after refreshing.'}, status=503)
    return JsonResponse({'linked': True})


@coach_access_required
@require_POST
def manage_booking(request):
    """Release the selected LMS appointment, optionally relinking it in the same transaction."""
    from curriculum_api.recording_identities import microsoft_user
    from . import views as v
    from .booking_availability import CoachAvailabilityUnavailable, lock_coach_calendar
    from .imported_meeting_ownership import MeetingOwnershipError
    from .imported_review_cancellation import cancel

    owner = authenticated_coach_email(request).strip().casefold()
    try:
        validator = v.ObjectValidator(v.parse_json_body(request))
        action = validator.text('action', required=True, choices={'release', 'replace'})
        learner_id = validator.integer('learnerId', required=True, minimum=1)
        key = validator.text('reviewKey', required=True, max_length=255)
        version = validator.text('bookingVersion', required=True, max_length=160)
        token = validator.text('reference', required=action == 'replace', max_length=8192)
        validator.check()
        context = read_reference(token) if action == 'replace' else None
    except (v.ValidationError, signing.BadSignature, KeyError, ValueError, TypeError):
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
            v.lock_learner_calendar(learner_id)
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
                v.cancel_reserved_calendar_event(record, release_version=version)
            if context:
                if record.graph_event_id == context['event'] or record.graph_immutable_event_id == event['id']:
                    raise ValueError('Choose a different Outlook meeting to replace this booking.')
                link_review(owner, learner_id, key, context, event, mailbox, released_record=record,
                            checked_profile=checked_profile)
    except (ReviewIdentityConflict, IntegrityError, MeetingOwnershipError):
        return JsonResponse({'detail': 'The meeting association could not be verified. The original booking was kept.'}, status=409)
    except (ValueError, v.LearnerCalendarConflict, ReviewCreationBlocked, v.ReviewTemplateUnavailableError) as exc:
        return JsonResponse({'detail': str(exc)}, status=409)
    except (CoachAvailabilityUnavailable, TimeoutError, RuntimeError):
        return JsonResponse({'detail': 'Calendar verification failed. Refresh and retry.'}, status=503)
    return JsonResponse({'action': action})
