"""Reconcile completed coach calls without changing a booking or a Teams event."""
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
import json
from urllib.parse import unquote
from zoneinfo import ZoneInfo

from django.db.models import Exists, OuterRef

from curriculum_api.recordings_calendar_policy import event_meeting_key
from .models import CoachingCalendarIndex, CoachingCalendarMeeting, CoachingRecordingJob
from .recordings_calendar import _email, _instant
from .recordings_calendar_media import calendar_key, event_context
from .recordings_media import in_session_window
from .recordings_parts import artifact_metadata, occurrence_parts


def _address(person):
    return _email(((person or {}).get('emailAddress') or {}).get('address'))


def _participants(event):
    return sorted(_address(person) for person in event.get('attendees') or [])


def _original(owner, event, context):
    return (event.get('sensitivity') == 'normal' and event.get('isCancelled') is False
            and event.get('isAllDay') is False and 'seriesMasterId' in event and event['seriesMasterId'] is None
            and _address(event.get('organizer')) == owner and event_meeting_key(event)
            and event_context(owner, event) == context)


def _same_invitation(original, current):
    attendees = _participants(original)
    return (current.get('watchEligible') is True and not current.get('isCancelled')
            and current.get('id') == original['id']
            and _address(current.get('organizer')) == _address(original.get('organizer'))
            and event_meeting_key(current) == event_meeting_key(original)
            and bool(attendees) and all(attendees) and attendees == _participants(current))


def _target(base, file):
    path = base.split('/')
    return (len(path) == 4 and path[0] == 'users' and path[1] and path[2] == 'onlineMeetings'
            and path[3] and unquote(path[3]) == file.get('meetingId'))


def _one_call(context, event, base, file, tenant):
    """A join URL or same-day timestamp alone cannot establish call identity."""
    owner = context['owner']
    attendees = _participants(event)
    if not (_original(owner, event, context) and event.get('iCalUId')
            and len(attendees) == 1 and attendees[0] not in ('', owner)
            and _target(base, file) and file.get('id') and file.get('callId')
            and file.get('contentCorrelationId')):
        return False
    user = ((file.get('meetingOrganizer') or {}).get('user') or {})
    if not tenant or user.get('tenantId') != tenant or user.get('id') != unquote(base.split('/')[1]):
        return False
    first, last = _instant(file.get('createdDateTime')), _instant(file.get('endDateTime'))
    window = (_instant(context['start']), _instant(context['end']))
    if in_session_window(first, last, window) is not False:
        return False
    zone = ZoneInfo('Europe/London')
    return len({stamp.astimezone(zone).date() for stamp in (*window, first, last)}) == 1


def _unique_booking(context, event, base):
    """Require a complete day, no second appointment and no other use of this target."""
    owner = context['owner']
    zone = ZoneInfo('Europe/London')
    day = _instant(context['start']).astimezone(zone).date()
    start = datetime.combine(day, time.min, zone).astimezone(timezone.utc)
    end = datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
    snapshot = CoachingCalendarIndex.objects.filter(owner_email=owner, starts_at__lte=start,
        ends_at__gte=end, source_success_at__gte=_instant(context['end'])).order_by('-source_success_at', '-key').first()
    if not snapshot:
        return False
    events = snapshot.meetings.filter(starts_at__lt=end, ends_at__gt=start,
        event__lmsHistoricalRecording__isnull=True).values_list('event', flat=True)
    matching = [row for row in events if row.get('id') == event['id']
                or event_meeting_key(row) == event_meeting_key(event)]
    if (len(matching) != 1 or not _same_invitation(event, matching[0])
            or event_context(owner, matching[0]) != context):
        return False
    uses = CoachingRecordingJob.objects.filter(kind='evidence', owner_email=owner, result__base=base)
    if uses.exclude(context__event=context['event']).exists():
        return False
    conflicts = uses.filter(context__start__lt=end.isoformat(), context__end__gt=start.isoformat()).exclude(context=context)
    # A previously verified recording-only row is not a second appointment.
    return all(binding == {'version': 1, 'scheduledContext': context}
               for binding in conflicts.values_list('result__lmsRecordingOnly', flat=True))


def _binding(context, event, base, file, tenant):
    fields = ('id', 'callId', 'contentCorrelationId', 'meetingId', 'createdDateTime', 'endDateTime')
    identity = [calendar_key(context), event['iCalUId'], event_meeting_key(event), _participants(event),
                base, tenant, *(file[key] for key in fields)]
    return {'tenant': tenant, 'identity': sha256(json.dumps(identity).encode()).hexdigest()}


def off_schedule_call(context, event, base, organizer, files, tenant):
    """Called only on a complete Graph list with no ordinary occurrence matches."""
    if (len(files) != 1 or organizer != context['owner']
            or not _one_call(context, event, base, files[0], tenant)
            or not _unique_booking(context, event, base)):
        return None
    return _binding(context, event, base, files[0], tenant)


def verified_call(job, artifact, *, current=None):
    """Recheck the server's binding and, for a provider read, the exact physical call."""
    proof = artifact.get('lmsOffSchedule')
    if not isinstance(proof, dict):
        return False
    from .recordings_jobs import job_key
    context, result = job.context, job.result
    event, base = result.get('event') or {}, result.get('base', '')
    saved = artifact.get('metadata') or {}
    if (job.owner_email != context.get('owner') or job.pk != job_key('evidence', context)
            or result.get('organizer') != job.owner_email
            or not _one_call(context, event, base, saved, proof.get('tenant'))
            or proof != _binding(context, event, base, saved, proof['tenant'])
            or saved.get('id') != artifact.get('graph_artifact_id')
            or saved.get('callId') != artifact.get('call_id')
            or saved.get('contentCorrelationId') != artifact.get('content_correlation_id')
            or _instant(saved.get('createdDateTime')) != _instant(artifact.get('created_datetime'))
            or _instant(saved.get('endDateTime')) != _instant(artifact.get('end_datetime'))):
        return False
    if current is not None:
        if (not _one_call(context, event, base, current, proof['tenant'])
                or proof != _binding(context, event, base, current, proof['tenant'])):
            return False
    return _unique_booking(context, event, base)


def _completed(job):
    from .recordings_jobs import job_key
    context, result = job.context, job.result
    event = result.get('event') or {}
    if (result.get('lmsRecordingOnly') or job.pk != job_key('evidence', context) or context.get('owner') != job.owner_email
            or result.get('organizer') != job.owner_email or not _original(job.owner_email, event, context)
            or job.last_success_at < _instant(context['end'])):
        return None
    files = result['artifacts']
    window = (_instant(context['start']), _instant(context['end']))
    parts = occurrence_parts([artifact_metadata(item) for item in files], window)
    if not parts or len(parts) != len(files):
        return None
    published = set()
    if any(item.get('lmsBunnyRecording') for item in files):
        from .recordings_bunny import retain_ready
        published = {item['graph_artifact_id'] for item in retain_ready(job, [])}
    for item in files:
        metadata = item.get('metadata') or {}
        if (item.get('artifact_type') != 'recording' or not _target(result.get('base', ''), metadata)
                or metadata.get('id') != item['graph_artifact_id'] or not metadata.get('callId')
                or _instant(metadata.get('createdDateTime')) != _instant(item['created_datetime'])
                or _instant(metadata.get('endDateTime')) != _instant(item['end_datetime'])
                or (item['graph_artifact_id'] not in published and (item.get('lmsBunnyRecording')
                    or not _instant(item.get('sourceCheckedAt')) or item.get('sourceAvailable') is not True))):
            return None
    return event


def moved_events(owner, start, end, events, using):
    """Only restore a proven move. Absence from the new page alone proves nothing."""
    present = {(event['id'], event['start']['dateTime']): event for event in events}
    jobs = CoachingRecordingJob.objects.using(using).filter(
        owner_email=owner, kind='evidence', last_success_at__isnull=False, error_code='',
        context__start__lt=end.isoformat(), context__end__gt=start.isoformat(),
        result__artifacts__0__isnull=False)
    history = []
    claimed = defaultdict(set)
    for job in jobs:
        for file in job.result.get('artifacts') or []:
            if isinstance(file, dict) and isinstance(file.get('graph_artifact_id'), str):
                claimed[file['graph_artifact_id']].add(job.pk)
        if (job.context.get('event'), job.context.get('start')) in present:
            continue
        try:
            original = _completed(job)
        except (TypeError, KeyError, ValueError, AttributeError):
            # Invalid historical data cannot authorize a restore or hide a fresh page.
            continue
        if original:
            history.append((job.context, original, job.result['artifacts']))
    if not history:
        return []

    # A move can cross months. Ignore a stale copy when a newer complete window
    # covers that occurrence, including a newer empty or cancelled calendar.
    current = defaultdict(dict)
    for (identity, stamp), projected in present.items():
        current[identity][stamp] = projected
    newer = CoachingCalendarIndex.objects.using(using).filter(owner_email=owner,
        starts_at__lt=OuterRef('ends_at'), ends_at__gt=OuterRef('starts_at'),
        source_success_at__gt=OuterRef('snapshot__source_success_at'))
    elsewhere = CoachingCalendarMeeting.objects.using(using).filter(
        snapshot__owner_email=owner, event__id__in={ctx['event'] for ctx, _, _ in history},
        event__lmsHistoricalRecording__isnull=True).exclude(starts_at__lt=end, ends_at__gt=start)
    for entry in elsewhere.filter(~Exists(newer)).values_list('event', flat=True):
        current[entry['id']][entry['start']['dateTime']] = entry
    restored = []
    for context, original, files in history:
        candidates = current[context['event']]
        if len(candidates) != 1 or any(len(claimed[item['graph_artifact_id']]) != 1 for item in files):
            continue
        replacement = next(iter(candidates.values()))
        if not _same_invitation(original, replacement):
            continue
        target = event_context(owner, replacement)
        window = (_instant(target['start']), _instant(target['end']))
        if (in_session_window(context['start'], context['end'], window) is not False
                or occurrence_parts([artifact_metadata(item) for item in files], window)):
            continue
        restored.append(original)
    return restored
