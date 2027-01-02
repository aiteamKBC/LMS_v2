"""New coaching recordings share the existing durable video worker, not another uploader."""
from datetime import date, datetime, time, timedelta
import hashlib
import json
import logging
import os
import re
import uuid
from urllib.parse import quote
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import connection, router, transaction
from django.db.models import Q
from django.utils import timezone

from curriculum_api.bunny_stream import BunnyStream, MissingProgrammeCollection, VideoImportError, library_secret
from curriculum_api.models import CurriculumVideoImport
from curriculum_api.recordings_external_policy import event_join_url
from curriculum_api.session_bunny_policy import signed_embed
from . import graph_delivery
from .graph_transport import GraphRequestError
from .models import CoachingRecordingJob
from .recordings_calendar import _instant
from .recordings_calendar_media import calendar_key, calendar_record, event_context

KIND = 'coach_recording'
COLLECTION_KIND = 'coach_collection'
CUTOVER_DAY = date(2026, 11, 26)
log = logging.getLogger(__name__)


def enabled():
    return os.environ.get('BUNNY_COACH_RECORDING_UPLOADS_ENABLED', '').lower() in ('true', '1', 'yes')


def eligible(context):
    start = _instant(context.get('start'))
    cutoff = datetime.combine(CUTOVER_DAY, time.min, ZoneInfo(settings.TIME_ZONE))
    return start is not None and start >= cutoff


def library_id():
    value = os.environ.get('BUNNY_COACH_STREAM_LIBRARY_ID', '').strip()
    if (not value.isdigit() or value in (os.environ.get('BUNNY_STREAM_LIBRARY_ID', '798153').strip(),
                                       os.environ.get('BUNNY_LIVE_STREAM_LIBRARY_ID', '796471').strip())):
        raise VideoImportError('The separate Coaches library is not configured.')
    if not library_secret(value, 'API_KEY') or not library_secret(value, 'TOKEN_KEY'):
        raise VideoImportError('Coaches library API and playback keys are required.')
    return value


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def queue_coach(coach):
    owner = str(coach.get('email') or '').strip().casefold()
    if not owner or '@' not in owner:
        raise VideoImportError('A saved coach identity is required.')
    library = library_id()
    fingerprint = _digest(['coach-collection-v1', library, owner])
    name = ' '.join(str(coach.get('name') or owner).split())[:180]
    row, _ = CurriculumVideoImport.objects.get_or_create(fingerprint=fingerprint, defaults={
        'id': uuid.uuid5(uuid.NAMESPACE_URL, fingerprint), 'target_kind': COLLECTION_KIND,
        'target_id': _digest(owner), 'component_id': '', 'library_id': library,
        'title': name, 'scope': {'owner_email': owner, 'collection_name': f'{name} [Coach:{_digest(owner)[:16]}]'},
    })
    if row.target_kind != COLLECTION_KIND or row.scope.get('owner_email') != owner or row.library_id != library:
        raise VideoImportError('The saved coach collection belongs to another identity.')
    return row


def ensure_collection(row, client):
    row.refresh_from_db()
    if row.target_kind != COLLECTION_KIND or str(client.library_id) != row.library_id:
        raise VideoImportError('The coach collection destination is invalid.')
    if row.collection_id:
        return row.collection_id
    name = row.scope['collection_name']
    try:
        destination = client.collection(row.target_id, name)
    except MissingProgrammeCollection:
        destination = ''
    if not destination:
        with transaction.atomic():
            current = CurriculumVideoImport.objects.select_for_update().get(pk=row.pk)
            if current.collection_id:
                return current.collection_id
            if current.scope.get('collection_create_pending'):
                raise VideoImportError('Coach collection creation awaits confirmation; no duplicate was created.')
            current.scope = {**current.scope, 'collection_create_pending': True}
            current.save(update_fields=['scope', 'updated_at'])
        destination = client.create_programme_collection(row.target_id, name)
    with transaction.atomic():
        current = CurriculumVideoImport.objects.select_for_update().get(pk=row.pk)
        if current.collection_id and current.collection_id != destination:
            raise VideoImportError('The coach has conflicting collections. Review is required.')
        current.collection_id, current.status, current.error = destination, 'ready', ''
        current.scope.pop('collection_create_pending', None)
        current.save(update_fields=['collection_id', 'status', 'error', 'scope', 'updated_at'])
    return destination


def enqueue_evidence(job, artifacts):
    """No Microsoft/Bunny calls; retries recover the same import IDs."""
    if not enabled() or not eligible(job.context):
        return artifacts
    from .recordings_parts import occurrence_parts, artifact_metadata
    from .recordings_recovery import verified_call
    context = job.context
    base = job.result.get('base') or ''
    if context.get('owner') != job.owner_email or not re.fullmatch(r'users/[^/]+/onlineMeetings/[^/?]+', base):
        raise VideoImportError('The verified coaching meeting identity is missing.')
    window = (_instant(context['start']), _instant(context['end']))
    selected = occurrence_parts([artifact_metadata(item) for item in artifacts], window)
    ids = {item['id'] for item in selected}
    output = []
    for artifact in artifacts:
        belongs = (verified_call(job, artifact) if 'lmsOffSchedule' in artifact
                   else artifact['graph_artifact_id'] in ids)
        if not belongs:
            raise VideoImportError('The recording belongs to another coaching occurrence.')
        source = 'https://graph.microsoft.com/v1.0/' + base + '/recordings/' + quote(artifact['graph_artifact_id'], safe='') + '/content'
        event_key = calendar_key(context)
        fingerprint = _digest(['coach-recording-v1', library_id(), event_key, artifact['graph_artifact_id']])
        asset, _ = CurriculumVideoImport.objects.get_or_create(fingerprint=fingerprint, defaults={
            'id': uuid.uuid5(uuid.NAMESPACE_URL, fingerprint), 'target_kind': KIND,
            'target_id': event_key, 'component_id': _digest(artifact['graph_artifact_id']),
            'source_url': source, 'source_at_start': source, 'title': 'Coaching meeting ' + context['start'],
            'library_id': library_id(), 'scope': {'context': context, 'owner_email': job.owner_email,
                'event_key': event_key, 'evidence_job': job.pk, 'microsoft_base': base,
                'graph_artifact_id': artifact['graph_artifact_id']},
        })
        if asset.target_kind != KIND or asset.source_at_start != source or asset.scope.get('context') != context:
            raise VideoImportError('The saved coaching recording scope changed.')
        output.append({**artifact, 'lmsBunnyRecording': projection(asset)})
    return output


def retain_ready(job, artifacts):
    """Microsoft retention must not erase a completed, verified Bunny recording."""
    found = {item['graph_artifact_id'] for item in artifacts}
    retained = []
    for item in job.result.get('artifacts', []):
        saved = item.get('lmsBunnyRecording') or {}
        if item['graph_artifact_id'] in found or saved.get('state') != 'ready':
            continue
        asset = CurriculumVideoImport.objects.filter(pk=saved.get('importId'), target_kind=KIND,
            target_id=calendar_key(job.context), status='ready', video_id=saved.get('videoId'),
            library_id=saved.get('libraryId')).first()
        if (asset and asset.scope.get('context') == job.context and asset.scope.get('evidence_job') == job.pk
                and asset.scope.get('graph_artifact_id') == item['graph_artifact_id']
                and asset.scope.get('playback_verified_video_id') == asset.video_id):
            retained.append({**item, 'sourceAvailable': False})
    return artifacts + retained


def projection(asset):
    return {'state': 'ready' if asset.status == 'ready' else 'failed' if asset.status == 'failed' else 'pending',
            'libraryId': asset.library_id, 'videoId': asset.video_id, 'collectionId': asset.collection_id,
            'importId': str(asset.pk), 'updatedAt': asset.updated_at.isoformat()}


def publish(asset):
    from curriculum_api.shared_recordings import reference_owner
    reference_owner(asset)
    database = router.db_for_write(CoachingRecordingJob) or 'default'
    with transaction.atomic(using=database):
        job = CoachingRecordingJob.objects.select_for_update().get(pk=asset.scope['evidence_job'])
        if job.owner_email != asset.scope['owner_email'] or job.context != asset.scope['context']:
            raise VideoImportError('The coaching evidence owner changed.')
        if not any(item.get('graph_artifact_id') == asset.scope['graph_artifact_id']
                   for item in job.result.get('artifacts', [])):
            raise VideoImportError('The coaching recording is no longer present in its saved occurrence.')
        files = [{**item, 'lmsBunnyRecording': projection(asset)}
                 if item['graph_artifact_id'] == asset.scope['graph_artifact_id'] else item
                 for item in job.result.get('artifacts', [])]
        job.result = {**job.result, 'artifacts': files}
        job.save(update_fields=['result', 'updated_at'])
    # The calendar projection cache is versioned by last_success_at, so evict
    # only this meeting's media entry without changing its discovery timestamp.
    from .recordings_jobs import evict_media
    evict_media(job)


def _completed_event(job, context):
    """A successful original snapshot can identify only its completed occurrence."""
    try:
        event = job.result.get('event')
        if (not isinstance(event, dict) or job.kind != 'evidence'
                or job.owner_email != context.get('owner') or job.context != context
                or not job.last_success_at or event.get('isCancelled')
                or event_context(context['owner'], event) != context
                or job.last_success_at < _instant(context['start'])
                or _instant(context['end']) > timezone.now()):
            return None
        return event
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def transfer(asset):
    from .recordings_api import _coaches
    from .recordings_calendar_sync import graph_target
    from .views import microsoft_graph_request
    from curriculum_api.recording_direct_fetch import transfer_direct
    from curriculum_api import shared_recordings as shared
    coaches = {item['email']: item for item in _coaches(active_only=True)}
    context = asset.scope['context']
    if not enabled() or not eligible(context) or asset.scope['owner_email'] not in coaches:
        raise VideoImportError('This coaching recording is outside the enabled owner and date scope.')
    if (asset.library_id != library_id() and not shared.is_reference(asset)) or asset.target_id != calendar_key(context):
        raise VideoImportError('The coaching recording destination changed.')
    if shared.is_reference(asset):
        shared.reference_owner(asset)
    job = CoachingRecordingJob.objects.get(pk=asset.scope['evidence_job'], owner_email=asset.scope['owner_email'])
    if job.context != context or job.result.get('base') != asset.scope['microsoft_base']:
        raise VideoImportError('The saved coaching meeting identity changed.')
    from curriculum_api.recording_identities import microsoft_user
    retained_original = False
    try:
        event = microsoft_graph_request('GET', f'users/{quote(microsoft_user(context["owner"]), safe="")}/events/{quote(context["event"], safe="")}'
            '?$select=id,start,end,organizer,onlineMeeting,onlineMeetingUrl,body,isCancelled',
            extra_headers={'Prefer': 'outlook.timezone="UTC"'})
    except GraphRequestError as error:
        if error.status_code != 404:
            raise
        original = _completed_event(job, context)
        if original is None or not event_join_url(original):
            raise
        # A missing calendar item cannot erase completed, saved evidence. The
        # same Teams target and fresh recording/occurrence checks below still
        # apply before any provider upload or publication.
        event, retained_original = original, True
    try:
        current_context = event_context(context['owner'], event)
    except (ValueError, TypeError, KeyError):
        raise VideoImportError('The coaching occurrence no longer has its saved schedule.') from None
    if event.get('isCancelled') or current_context['event'] != context['event']:
        raise VideoImportError('The coaching occurrence was cancelled or rescheduled.')
    if current_context != context:
        # A completed call keeps its original occurrence when somebody later
        # moves this same calendar event. Require the previously successful,
        # exact original snapshot; never reinterpret a future/rescheduled slot.
        if _completed_event(job, context) is None:
            raise VideoImportError('The coaching occurrence was cancelled or rescheduled.')
        retained_original = True
    base, organizer = graph_target(context, event)
    if base != job.result['base']:
        raise VideoImportError('The coaching Teams meeting changed.')
    artifact = next((item for item in job.result.get('artifacts', [])
                     if item['graph_artifact_id'] == asset.scope['graph_artifact_id']), None)
    if artifact is None or asset.source_url != asset.source_at_start:
        raise VideoImportError('The coaching source recording is no longer linked.')
    from .recordings_parts import occurrence_parts
    current = microsoft_graph_request('GET', base + '/recordings/' + quote(asset.scope['graph_artifact_id'], safe=''))
    window = (_instant(context['start']), _instant(context['end']))
    belongs = current.get('id') == asset.scope['graph_artifact_id'] and occurrence_parts([current], window)
    if 'lmsOffSchedule' in artifact:
        from .recordings_recovery import verified_call
        belongs = (bool(current) and not retained_original and organizer == job.owner_email
                   and verified_call(job, artifact, current=current))
    elif current.get('id') == asset.scope['graph_artifact_id'] and not belongs:
        # Early/restarted recording parts can sit outside the timetable. Only a
        # fresh complete Graph list may anchor their shared physical call ID.
        from curriculum_api.session_graph import collection
        from .views import get_graph_settings
        parts = collection(microsoft_graph_request, base + '/recordings', get_graph_settings()['base_url'])
        target = next((part for part in parts if part.get('id') == current['id']), None)
        identity_fields = ('id', 'callId', 'contentCorrelationId', 'createdDateTime', 'endDateTime')
        if target and all(target.get(field) == current.get(field) for field in identity_fields):
            belongs = occurrence_parts([current], window, anchors=parts)
    if not belongs:
        raise VideoImportError('Microsoft no longer associates this recording with the saved coaching occurrence.')
    if retained_original:
        asset.scope = {**asset.scope, 'original_occurrence_retained': True}
    if shared.is_reference(asset):
        shared.use_reference(asset)
        if asset.status == 'ready':
            refresh_captions(asset, job=job, artifact=artifact)
        return
    client = BunnyStream(asset.library_id)
    collection = queue_coach(coaches[asset.scope['owner_email']])
    asset.collection_id = ensure_collection(collection, client)
    asset.save(update_fields=['collection_id', 'scope', 'updated_at'])
    video = transfer_direct(asset, client, asset.source_url, {**artifact, 'organizer_email': organizer})
    asset.status = 'ready' if video and video.get('status') == 4 else 'processing'
    if shared.is_reference(asset):
        if asset.status == 'ready':
            refresh_captions(asset, job=job, artifact=artifact)
        return
    if asset.status == 'ready':
        resolutions = [value.strip() for value in str(video.get('availableResolutions') or '').split(',') if value.strip()]
        if len(resolutions) != 1 or resolutions[0] not in ('240p', '360p', '480p', '720p'):
            raise VideoImportError('Coaches recordings require one encoded resolution, up to 720p. Review this library before publication.')
        client.verify_embed(signed_embed(asset.library_id, asset.video_id),
            referrer='https://lms.kentbusinesscollege.org/')
        asset.scope = {**asset.scope, 'playback_verified_video_id': asset.video_id}
        asset.save(update_fields=['scope', 'updated_at'])
        refresh_captions(asset, job=job, artifact=artifact, client=client)


def _saved_caption_text(scope):
    content = scope.get('microsoft_captions_vtt')
    text = content.lstrip('\ufeff \t\r\n') if isinstance(content, str) else ''
    return text if text.startswith('WEBVTT') else None


def _missing_caption_delay(artifact, now):
    if not isinstance(artifact, dict):
        return 3600
    finish = _instant(artifact.get('end_datetime'))
    if not finish or finish > now:
        return 3600
    age = (now - finish).total_seconds()
    if graph_delivery.enabled():
        return min(21600, graph_delivery.next_check(finish, now))
    return 300 if age < 3600 else 3600 if age < 86400 else 21600


def _wake_caption_references(asset, now):
    """The original has verified text: let its exact shared players copy it now."""
    missing = (Q(scope__microsoft_captions_vtt__isnull=True) | Q(scope__microsoft_captions_vtt=None)
               | ~Q(scope__microsoft_captions_vtt__startswith='WEBVTT'))
    rows = CurriculumVideoImport.objects.filter(target_kind=KIND, status='ready',
        library_id=asset.library_id, video_id=asset.video_id,
        scope__shared_recording_owner_id=str(asset.pk)).filter(
        ~Q(scope__captions_state='ready') | missing).exclude(pk=asset.pk)
    # Advance only the retry clock. Each reference still runs reference_owner's
    # source/occurrence checks before copying text or acknowledging completion.
    after = None
    while True:
        with transaction.atomic():
            page = list((rows.filter(pk__gt=after) if after is not None else rows)
                        .select_for_update().order_by('pk')[:100])
            if not page:
                return
            for reference in page:
                reference.scope = {**reference.scope, 'captions_next_check': now.isoformat()}
            CurriculumVideoImport.objects.bulk_update(page, ['scope'], batch_size=100)
            after = page[-1].pk


def _save_caption_scope(asset, expected, updated):
    """Do not replace a newer wake-up or concurrent identity/scope update."""
    destination = {name:getattr(asset,name) for name in ('target_id','component_id','source_url',
        'source_at_start','library_id','collection_id','video_id')}
    states = ('queued','processing','uploading','ready')
    saved = CurriculumVideoImport.objects.filter(pk=asset.pk, target_kind=KIND, status__in=states, **destination,
        scope=expected).update(scope=updated, updated_at=timezone.now())
    if saved:
        asset.scope = dict(updated)
        return True
    # Leave the winner's durable retry clock intact. The next ordinary worker
    # pass re-reads the verified owner; no provider or media work is repeated here.
    current = CurriculumVideoImport.objects.get(pk=asset.pk)
    if current.status in states and all(getattr(current,key)==value for key,value in destination.items()):
        # transfer() can have verified readiness in memory before process()
        # persists it. A text-journal race must not undo that media decision.
        asset.scope = dict(current.scope)
    else:
        asset.refresh_from_db()
    return False


def refresh_captions(asset, *, job=None, artifact=None, client=None):
    """Late transcripts retry independently; never invalidate a playable video."""
    from .recordings_transcripts import recording_captions
    from curriculum_api.shared_recordings import is_reference, reference_owner
    expected_scope = dict(asset.scope)
    saved_text = _saved_caption_text(asset.scope)
    has_text = bool(saved_text)
    if asset.scope.get('captions_state') == 'ready' and (not is_reference(asset) or has_text):
        if saved_text and saved_text != asset.scope.get('microsoft_captions_vtt'):
            _save_caption_scope(asset, expected_scope,
                {**asset.scope, 'microsoft_captions_vtt': saved_text, 'captions_text_state': 'ready'})
        return
    failure = None
    content = None
    track_ready = False
    try:
        job = job or CoachingRecordingJob.objects.get(pk=asset.scope['evidence_job'])
        if job.context != asset.scope['context'] or job.owner_email != asset.scope['owner_email']:
            raise VideoImportError('The caption occurrence identity changed.')
        artifact = artifact or next(item for item in job.result.get('artifacts', [])
            if item['graph_artifact_id'] == asset.scope['graph_artifact_id'])
        if is_reference(asset):
            owner = reference_owner(asset)
            ready = (owner.scope.get('captions_state') == 'ready'
                     or owner.scope.get('lmsEnglishCaptions', {}).get('state') in ('ready', 'retained'))
            track_ready = ready
            state = 'ready' if ready else 'pending'
            asset.scope = {**asset.scope, 'captions_source_import_id': str(owner.pk)}
            content = saved_text or _saved_caption_text(owner.scope)
            same_endpoint = bool(job.result.get('base') and owner.scope.get('microsoft_base') == job.result['base'])
            if not content and (ready or not same_endpoint):
                # Legacy owners can have a provider track without a local VTT.
                # Another verified endpoint may also have its own matching text.
                # Retain both existing occurrence-verified text fallbacks.
                content = recording_captions(calendar_record(job.context), job, artifact)
            if content:
                asset.scope = {**asset.scope, 'microsoft_captions_vtt': content}
            reason = '' if ready else 'shared_source_pending'
        else:
            content = saved_text or recording_captions(calendar_record(job.context), job, artifact)
            if content:
                if not _save_caption_scope(asset, expected_scope,
                        {**asset.scope, 'microsoft_captions_vtt': content}):
                    return
                expected_scope = dict(asset.scope)
            if content:
                (client or BunnyStream(asset.library_id)).caption(asset.video_id, content, label='English (Microsoft Teams)')
            state = 'ready' if content else 'pending'
            reason = '' if content else 'waiting_matching_transcript'
    except Exception as error:
        failure = error
        state = 'ready' if track_ready else 'failed'
        reason = 'caption_delivery_failed'
    scope = dict(asset.scope)
    now = timezone.now()
    delay = _missing_caption_delay(artifact, now) if not content and artifact else 3600
    if failure is not None:
        from curriculum_api.recording_retry import failure_details
        from curriculum_api.recording_backoff import retry_delay
        previous = scope.get('captions_failures', 0)
        failures = min(1_000_000, previous + 1) if type(previous) is int and previous >= 0 else 1
        scope.update(captions_failure=failure_details(failure, 'publication'), captions_failures=failures)
        delay = retry_delay(failures, identity='captions:' + str(asset.pk), failure=failure)
    else:
        scope.pop('captions_failure', None)
        scope.pop('captions_failures', None)
    text_state = 'ready' if content else 'failed' if failure is not None else 'pending'
    updated_scope = {**scope, 'captions_state': state, 'captions_reason': reason, 'captions_text_state': text_state,
                   'captions_checked_at': now.isoformat(),
                   'captions_next_check': (now + timedelta(seconds=delay)).isoformat()}
    if not _save_caption_scope(asset, expected_scope, updated_scope):
        return
    if content and state == 'ready' and not is_reference(asset):
        try:
            _wake_caption_references(asset, now)
        except Exception as error:
            # Their existing durable clocks still retry; a failed optimization
            # must not invalidate this original's confirmed provider track.
            log.warning('Caption reference clocks will resume normally (%s).', type(error).__name__)


def saved_transcript(record, job):
    """Read only already verified text for this authorized owner and occurrence."""
    if not job or not any(item.get('lmsBunnyRecording') for item in job.result.get('artifacts', [])):
        return None
    from .recordings_media import session_window
    from .recordings_calendar_media import calendar_context
    start, end = session_window(record)
    context = calendar_context(record.owner_email, record.graph_event_id, start, end)
    if context != job.context or record.event_key != calendar_key(context):
        raise ValueError('The saved transcript occurrence changed.')
    ids = {item['graph_artifact_id'] for item in job.result.get('artifacts', [])}
    rows = CurriculumVideoImport.objects.filter(target_kind=KIND, target_id=record.event_key,
        scope__owner_email=record.owner_email, scope__evidence_job=job.pk).order_by('created_at')
    parts, stamps = [], []
    for asset in rows:
        text = asset.scope.get('microsoft_captions_vtt')
        if (asset.scope.get('context') == context and asset.scope.get('graph_artifact_id') in ids
                and isinstance(text, str) and text.lstrip().startswith('WEBVTT')):
            parts.append(text)
            stamps.append(asset.updated_at)
    if not parts:
        return None
    return {'content': '\n\n'.join(dict.fromkeys(parts)), 'source': 'lms', 'durationSeconds': None,
            'partCount': len(set(parts)), 'updatedAt': max(stamps).isoformat()}


def playback(job, artifact):
    """Called only after the existing endpoint has authorized this occurrence."""
    saved = artifact.get('lmsBunnyRecording') or {}
    if not saved:
        return None
    asset = CurriculumVideoImport.objects.filter(pk=saved.get('importId'), target_kind=KIND,
        target_id=calendar_key(job.context), library_id=saved.get('libraryId'), video_id=saved.get('videoId')).first()
    if (not asset or asset.scope.get('evidence_job') != job.pk or asset.scope.get('context') != job.context
            or asset.scope.get('graph_artifact_id') != artifact['graph_artifact_id']):
        raise VideoImportError('The coaching player belongs to another recording scope.')
    if asset.status != 'ready' or asset.scope.get('playback_verified_video_id') != asset.video_id:
        raise VideoImportError('This coaching recording is still being prepared.')
    from curriculum_api.shared_recordings import reference_owner
    reference_owner(asset)
    return {'kind': 'bunny', 'url': signed_embed(asset.library_id, asset.video_id),
            'libraryId': asset.library_id, 'videoId': asset.video_id}


def _discover_windows(start, now):
    from .recordings_api import _coaches
    from .recordings_jobs import ensure_jobs
    scheduled = graph_delivery.enabled()
    if scheduled and connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            cursor.execute("""UPDATE "Feedback".graph_discovery SET next_scan=now()+%s
                WHERE singleton AND next_scan<=now() RETURNING singleton""", [timedelta(seconds=graph_delivery.GRAPH_RECOVERY)])
            if not cursor.fetchone():
                return
    # Monthly windows bound Graph scans and include all unobserved days since
    # cutover. Saved jobs continue refreshing, even if nobody opens Quality.
    windows = []
    horizon = now + timedelta(seconds=graph_delivery.GRAPH_RECOVERY) if scheduled else now
    for coach in _coaches(active_only=True):
        row = queue_coach(coach)
        try:
            ensure_collection(row, BunnyStream(row.library_id))
        except VideoImportError as failure:
            row.error = str(failure)
            row.save(update_fields=['error', 'updated_at'])
        cursor = start
        while cursor <= horizon:
            end = cursor + timedelta(days=28)
            window = ('calendar', {'owner': coach['email'], 'start': cursor.isoformat(), 'end': end.isoformat()})
            if scheduled:
                windows.append(window)
            else:
                ensure_jobs([window])
            cursor += timedelta(days=28)
    for offset in range(0, len(windows), 200):
        ensure_jobs(windows[offset:offset+200], background=True, include_result=False)


def run_pending(limit=10):
    """Always drain due imports, even between calendar discovery sweeps."""
    if not enabled():
        return 0
    limit = max(1, min(limit, 100))
    from .recordings_jobs import run_one
    from curriculum_api.recording_retry import run_pending as retry_recordings
    now = timezone.now()
    start = datetime.combine(CUTOVER_DAY, time.min, ZoneInfo(settings.TIME_ZONE))
    try:
        _discover_windows(start, now)
    except Exception as exc:
        if not graph_delivery.enabled():
            raise
        log.warning('Coach calendar discovery deferred (%s).', type(exc).__name__)
    for index in range(limit):
        options = {'not_before': _instant(start)}
        if index % 5 == 4:
            options['prefer_overdue'] = True
        if run_one(('calendar', 'evidence', 'attendance'), **options) is None:
            break
    checked = retry_recordings(limit=limit, kinds=(KIND,))
    captions = caption_candidates(limit=limit, now=now)
    for row in captions:
        refresh_captions(row)
    return checked


def caption_candidates(*, limit, now):
    """Ready legacy references can still lack their downloadable timed text."""
    missing_text = (Q(scope__microsoft_captions_vtt__isnull=True) | Q(scope__microsoft_captions_vtt=None)
                    | ~Q(scope__microsoft_captions_vtt__startswith='WEBVTT'))
    legacy_reference = (Q(scope__captions_source_import_id__isnull=False)
                        & ~Q(scope__captions_source_import_id=None)
                        & ~Q(scope__captions_source_import_id='') & missing_text)
    work = (Q(scope__captions_state__isnull=True) | ~Q(scope__captions_state='ready') | legacy_reference)
    return CurriculumVideoImport.objects.filter(target_kind=KIND, status='ready').filter(work).filter(
        Q(scope__captions_next_check__isnull=True) | Q(scope__captions_next_check__lte=now.isoformat())).order_by('updated_at')[:limit]
