"""Attach one verified Outlook occurrence without changing the review or its booking."""
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from .auth import authenticated_coach_email, coach_access_required
from .migrated_session_scope import booking_window
from .models import CoachCalendarEvent, CoachingRecordingJob, ReviewMeetingEvidenceLink
from .outlook_review_links import (
    PREFIX, assigned_profile, bookings_for_occurrence, invites_another_learner, lock_review_occurrence,
    occurrence_keys, slot, verify_linkable_occurrence,
)
from .recordings_calendar import _instant
from .recordings_calendar_media import calendar_context, calendar_key, calendar_record, calendar_reference
from .recordings_parts import merge_transcripts


def attach_evidence(owner, learner_id, review_key, context, event, *, linked_by_admin_id=None):
    from .recordings_jobs import ensure_jobs
    from .views import find_generated_timetable_event

    verify_linkable_occurrence(context, event)
    keys = occurrence_keys(event)
    evidence_key = calendar_key(context)
    try:
        booking_slot = slot(event)
    except ValueError:
        booking_slot = None

    with transaction.atomic():
        lock_review_occurrence(owner, learner_id, keys[0])
        profile = assigned_profile(owner, learner_id)
        if invites_another_learner(owner, profile.email, event):
            raise ValueError('The invitation names another learner on your caseload.')
        base, _ = find_generated_timetable_event(owner, review_key)
        if (not base or base.get('eventKey') != review_key or str(base.get('learnerId')) != str(learner_id)
                or base.get('bookingOnly') or base.get('source') not in ('mcr', 'progress-review', 'review')
                or not (base.get('reviewSource') == 'aptem' or base.get('reviewTemplateId') or base.get('reviewInstanceId'))):
            raise ValueError('Choose a review from this learner’s timeline.')

        instance_id = base.get('reviewInstanceId') or None
        target = Q(review_key=review_key)
        if instance_id:
            target |= Q(review_instance_id=instance_id)
        existing = ReviewMeetingEvidenceLink.objects.filter(target).first()
        if existing:
            if (existing.calendar_key == evidence_key and existing.occurrence_key == keys[0]
                    and existing.owner_email == owner and existing.learner_id == learner_id):
                return
            raise ValueError('This review already has a Teams evidence attachment.')
        if ReviewMeetingEvidenceLink.objects.filter(Q(occurrence_key=keys[0]) | Q(calendar_key=evidence_key)).exists():
            raise ValueError('This Outlook meeting is already attached to another review.')
        if bookings_for_occurrence(owner, context, event, keys, booking_slot).exists():
            raise ValueError('This Outlook meeting already belongs to an LMS booking.')

        booking = Q(event_key__in={review_key, base.get('calendarEventKey') or review_key})
        if instance_id:
            booking |= Q(review_instance_id=instance_id)
        if (base.get('meetingLink') or base.get('graphWebLink') or CoachCalendarEvent.objects.filter(
                booking, learner_profile_id=learner_id, owner_email__iexact=owner,
        ).exclude(sync_state='cancelled').filter(
            ~Q(graph_event_id='') | ~Q(graph_immutable_event_id='') | ~Q(meeting_link=''),
        ).exists()):
            raise ValueError('This review already has a Teams meeting.')

        ReviewMeetingEvidenceLink.objects.create(
            review_key=review_key, review_instance_id=instance_id, learner_id=learner_id, owner_email=owner,
            occurrence_key=keys[0], calendar_key=evidence_key, context=context, linked_by_admin_id=linked_by_admin_id,
        )
        ensure_jobs([('review-evidence', context)], include_result=False)


@coach_access_required
@require_GET
def review_evidence(request):
    from curriculum_api.review_management.domain import occurrence_identity as review_instances
    from .views import _authorized_review_instance

    review_key = request.GET.get('reviewKey', '').strip()
    instance_id = request.GET.get('instanceId', '').strip()
    if bool(review_key) == bool(instance_id) or max(len(review_key), len(instance_id)) > 255:
        return JsonResponse({'detail': 'Choose a review.'}, status=400)
    owner = authenticated_coach_email(request).strip().casefold()
    links = ReviewMeetingEvidenceLink.objects.filter(owner_email=owner)
    bookings = CoachCalendarEvent.objects.filter(
        owner_email__iexact=owner, idempotency_key__startswith=PREFIX, sync_state='synced',
        event_type__in=('mcr', 'progress-review'),
    ).exclude(status='cancelled').exclude(graph_event_id='').exclude(meeting_link='')
    if review_key or instance_id.startswith('imported-review:'):
        key = review_key or instance_id
        link = links.filter(review_key=key).first()
        bookings = bookings.filter(event_key=key)
    else:
        instance, failure = _authorized_review_instance(request, instance_id)
        if failure is not None:
            return failure
        learner_id, template_id = instance['learner_id'], instance['review_template_id']
        occurrence_ref = instance.get('occurrence_ref') or ''
        if occurrence_ref.startswith('manual:'):
            key = review_instances.review_calendar_event_key_manual(learner_id, template_id, occurrence_ref.removeprefix('manual:'))
        else:
            key = review_instances.review_calendar_event_key(learner_id, template_id, instance.get('occurrence_number'))
        link = links.filter(Q(review_instance_id=instance_id) | Q(review_key=key), learner_id=learner_id).first()
        bookings = bookings.filter(Q(review_instance_id=instance_id) | Q(event_key=key), learner_profile_id=learner_id)

    candidates = list(bookings[:2])
    booking = candidates[0] if len(candidates) == 1 else None
    for item in (link, booking):
        if not item:
            continue
        try:
            assigned_profile(owner, item.learner_id, lock=False)
        except ValueError:
            return JsonResponse({'detail': 'Review not found.'}, status=404)
    result = {'link': {
        'eventKey': link.calendar_key, 'reference': calendar_reference(link.context),
        'startsAt': link.context['start'],
    } if link else None}
    if booking:
        start, _ = booking_window(booking)
        if start:
            result['booking'] = {'eventKey': booking.event_key, 'startsAt': start.isoformat()}
    response = JsonResponse(result)
    response['Cache-Control'] = 'private, no-store'
    return response


def refresh_linked_evidence(row):
    from . import graph_delivery
    from .recordings_jobs import complete, ensure_jobs, source_details
    from .recordings_transcripts import microsoft_transcript

    context = row.context
    link = ReviewMeetingEvidenceLink.objects.filter(calendar_key=calendar_key(context), owner_email=row.owner_email).first()
    if not link or link.context != context:
        complete(row, {})
        return
    now = timezone.now()
    start, end = _instant(context['start']), _instant(context['end'])
    due = end if graph_delivery.enabled() else start
    if due > now:
        complete(row, {}, seconds=(due - now).total_seconds())
        return

    if not row.result.get('requested'):
        # A newly attached historical occurrence gets a fresh check regardless of its age.
        ensure_jobs([('evidence', context), ('attendance', context)], refresh=True, include_result=False)
        complete(row, {'requested': True}, seconds=60 if graph_delivery.enabled() else 30)
        return

    record = calendar_record(context)
    source = source_details(record)
    result = row.result
    if source and source.last_success_at and source.last_success_at >= link.created_at and source.result.get('noTeams'):
        complete(row, result)
        return
    has_source = source and source.result.get('base')
    if has_source:
        transcript = microsoft_transcript(record, source)['transcript']
        if transcript:
            if result.get('transcript'):
                transcript = merge_transcripts(result['transcript'], transcript)
            result = {**result, 'transcript': transcript}

    # Retry while Teams may still be publishing files. A transcript acquired
    # before the appointment ends can gain more parts during the call.
    deadline = max(end, link.created_at) + timedelta(days=1)
    settled = result.get('transcript') and now >= end + timedelta(minutes=5)
    interval = 300 if has_source or (source and source.error_code) else 30
    if graph_delivery.enabled():
        interval = graph_delivery.next_check(max(end, link.created_at), now)
    retry = None if settled or now >= deadline else min(interval, (deadline - now).total_seconds())
    complete(row, result, seconds=retry)


def saved_linked_transcript(record):
    from .recordings_jobs import job_key

    if getattr(record, 'event_type', '') != 'coach-calendar' or not getattr(record, 'calendar_window', None):
        return None
    context = calendar_context(record.owner_email, record.graph_event_id, *record.calendar_window)
    job = CoachingRecordingJob.objects.filter(pk=job_key('review-evidence', context)).first()
    return job.result.get('transcript') if job and job.context == context else None
