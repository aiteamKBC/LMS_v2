"""Keep verified completed calls visible at their original calendar occurrence."""
from curriculum_api.models import CurriculumVideoImport
from coach_api.models import CoachingRecordingJob
from coach_api.recordings.infrastructure.recordings_calendar_media import calendar_key, event_context


def _retained_meetings(owners, start, end):
    """Use the same published-evidence checks for display and link renewal."""
    from django.conf import settings
    from zoneinfo import ZoneInfo
    from coach_api.recordings_bunny import CUTOVER_DAY
    if end.astimezone(ZoneInfo(settings.TIME_ZONE)).date() < CUTOVER_DAY:
        return []
    assets = list(CurriculumVideoImport.objects.filter(target_kind='coach_recording', status='ready',
        scope__owner_email__in=owners, scope__original_occurrence_retained=True,
        scope__context__start__lt=end.isoformat(), scope__context__end__gt=start.isoformat()))
    if not assets:
        return []
    jobs = {job.pk: job for job in CoachingRecordingJob.objects.filter(kind='evidence', owner_email__in=owners,
        last_success_at__isnull=False, pk__in=[asset.scope.get('evidence_job') for asset in assets])}
    seen, output = set(), []
    for asset in assets:
        owner = asset.scope.get('owner_email')
        job = jobs.get(asset.scope.get('evidence_job'))
        if (not job or job.owner_email != owner or job.context != asset.scope.get('context')
                or job.context.get('owner') != owner
                or asset.scope.get('playback_verified_video_id') != asset.video_id):
            continue
        event = job.result.get('event') or {}
        artifact = next((item for item in job.result.get('artifacts', [])
                         if item.get('graph_artifact_id') == asset.scope.get('graph_artifact_id')), {})
        published = artifact.get('lmsBunnyRecording') or {}
        try:
            context = event_context(owner, event)
            matches = context == job.context and asset.target_id == calendar_key(context)
        except (ValueError, TypeError, KeyError):
            matches = False
        if (not matches or event.get('isCancelled') or published.get('state') != 'ready'
                or published.get('importId') != str(asset.pk) or published.get('videoId') != asset.video_id
                or published.get('libraryId') != asset.library_id or (owner, asset.target_id) in seen):
            continue
        seen.add((owner, asset.target_id))
        output.append({'event': {**event, 'lmsHistoricalRecording': True}, 'snapshot__owner_email': owner,
                       'snapshot__source_success_at': job.last_success_at})
    return output


def retained_events(owner, start, end, events):
    """Append only published historical calls, never recreate a Microsoft event."""
    retained = _retained_meetings([owner], start, end)
    if not retained:
        return events
    seen = {calendar_key(event_context(owner, event)) for event in events}
    return [*events, *(row['event'] for row in retained
                       if calendar_key(event_context(owner, row['event'])) not in seen)]


def retained_meeting(identity, owners, start, end):
    """Resolve only a verified published original, within current owner grants."""
    from coach_api.recordings_links import meeting_id
    return next((row for row in _retained_meetings(owners, start, end)
                 if meeting_id(row['snapshot__owner_email'], row['event']) == identity), None)
