"""Match a New Era quote to an existing authorised coaching recording."""
from functools import partial
from types import SimpleNamespace
from urllib.error import HTTPError

from django.core.handlers.asgi import ASGIRequest
from django.http import HttpResponse, JsonResponse

from coach_api import recordings_api, recordings_transport
from coach_api.recordings_calendar import _instant
from coach_api.recordings_calendar_media import calendar_context, calendar_reference, event_context
from coach_api.recordings_parts import artifact_metadata, occurrence_parts

from . import media
from .core import Blocked, digest, require


def check_recording(metadata, record):
    require(metadata.get('id') == record['recording_id']
            and metadata.get('contentCorrelationId') == record['correlation_id']
            and _instant(metadata.get('createdDateTime')) == _instant(record['start'])
            and _instant(metadata.get('endDateTime')) == _instant(record['finish']),
            'recording_unverified')


def authorised_source(account, row, record, item):
    # Derive the calendar reference exclusively from the matched server-side
    # occurrence. Never accept a coach, event, recording or reference from GET.
    context = calendar_context(row['coach_email'], row['event_id'], row['start_at'], row['end_at'])
    lookup = SimpleNamespace(login_account=account, GET={'reference': calendar_reference(context)})
    occurrence, failure = recordings_api._authorised_record(lookup)
    if failure is not None:
        if failure.status_code >= 500:
            raise Blocked('source_unavailable', 503)
        raise Blocked('inaccessible', 403)
    job = recordings_api.source_details(occurrence, discover=False)
    require(job and job.kind == 'evidence' and job.context == context
            and job.owner_email.strip().casefold() == context['owner'], 'recording_unverified')
    event = job.result.get('event') or {}
    require(event and not event.get('isCancelled') and event_context(context['owner'], event) == context,
            'recording_unverified')
    base = job.result.get('base')
    url = media.endpoint(item.parts[0].media)
    require(base and url.rsplit('/recordings/', 1)[0] == media.GRAPH + base, 'recording_unverified')
    found = [artifact_metadata(a) for a in job.result.get('artifacts', [])
             if a.get('artifact_type', 'recording') == 'recording'
             and a.get('graph_artifact_id') == record['recording_id']]
    require(len(found) == 1 and occurrence_parts(found, (row['start_at'], row['end_at'])),
            'recording_unverified')
    check_recording(found[0], record)
    return base, url


def play(request, row, record, item, start, end, stream, binding, *, moment=False, storage_action=None):
    if storage_action:
        require(moment and stream and 0 <= start < end and end-start <= 45000, 'invalid_quote', 400)
    base, url = authorised_source(request.login_account, row, record, item)
    try:
        # Verify the same recording on each range request. The browser only
        # receives a version bound to this account, report and timed quote.
        with media.fetch(url) as response:
            current = response.json()
        check_recording(current, record)
        revision = (base, current['id'], current['contentCorrelationId'],
                    current.get('@odata.etag'), current.get('lastModifiedDateTime'))
        version = digest(binding, *revision)
        if moment:
            from . import moment_store
            from .clip_encoder import render
            version = digest('clip-only-v1', version)
            if not stream:
                manifest = dict(version=version, start=start, end=end, clipOnly=True)
                if moment_store.enabled():
                    manifest['saveOnPlay'] = True
                return JsonResponse(manifest)
            encode = partial(render, base, record['recording_id'], start, end)
            session_id = getattr(getattr(request, 'login_session', None), 'pk', None)
            if session_id:
                from .auto_clips import prepared
                encode = partial(prepared, session_id, version, encode)
            if storage_action:
                # The stored identity survives a re-login, unlike the playback version.
                quote = request.GET['quote']
                identity = digest('moment-v1', row['ref'], quote, item.original, start, end, *revision)
                if storage_action == 'prepare':
                    # Only the completion monitor can call this. Never upload before playback.
                    require(session_id, 'inaccessible', 403)
                    if moment_store.enabled():
                        try:
                            moment_store.retrieve(row['ref'], quote, identity)
                            return
                        except Blocked as exc:
                            if exc.code != 'missing':
                                raise
                    encode()
                    return
                create = None
                if storage_action == 'save-moment':
                    require(request.method == 'POST' and request.GET.get('version') == version, 'source_changed')
                    require(not request.headers.get('Range'), 'range', 416)
                    create = encode
                else:
                    require(request.GET.get('clip') == identity, 'source_changed')
                data, link = moment_store.retrieve(row['ref'], quote, identity, create)
                response = media.private(request.headers.get('Range'), len(data), lambda a,b: [data[a:b+1]])
                response['X-Moment-Link'] = link
                response['Content-Disposition'] = 'inline; filename="positive-moment.mp4"'
                return response
            require(request.GET.get('version') == version, 'source_changed')
            require(not request.headers.get('Range'), 'range', 416)
            clip = encode()
            return HttpResponse(clip, content_type='video/mp4', headers={
                'Content-Disposition': 'inline; filename="positive-moment.mp4"',
                'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'private, no-store',
            })
        if not stream:
            return JsonResponse(dict(version=version, start=start, end=end))
        require(request.GET.get('version') == version, 'source_changed')
        try:
            byte_range = recordings_transport.valid_range(request.headers.get('Range'))
        except ValueError as exc:
            raise Blocked('range', 416) from exc
        return recordings_transport.recording_response(
            base, record['recording_id'], preview=True, byte_range=byte_range,
            asynchronous=isinstance(request, ASGIRequest))
    except HTTPError as exc:
        exc.close()
        if exc.code in (401, 403):
            raise Blocked('inaccessible', 403) from exc
        if exc.code == 404:
            raise Blocked('missing', 404) from exc
        raise Blocked('source_unavailable', 503) from exc
