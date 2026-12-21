"""Verified Teams resources for an imported review: target, transcripts and the Graph read.

Moved from reviews/api/migrated_intelligence_views.py so application code can use
it without importing the HTTP layer. Bodies are unchanged.
"""
from urllib.parse import urlsplit
from uuid import UUID


def _graph_target_failure(exc):
    """Imported adapter diagnostics; never expose provider bodies or target IDs."""
    cause = exc.__cause__ or exc
    upstream = getattr(cause, 'code', None)
    status, code, detail = {
        401: (502, 'GRAPH_AUTHENTICATION_FAILED', 'Microsoft could not authenticate the meeting service.'),
        403: (403, 'GRAPH_PERMISSION_ERROR', 'Microsoft denied access to this meeting. Ask support to check organizer access.'),
        404: (404, 'GRAPH_MEETING_NOT_FOUND', 'Microsoft could not find the linked meeting for this organizer.'),
        429: (429, 'GRAPH_THROTTLED', 'Microsoft temporarily limited meeting requests. Wait before checking again.'),
    }.get(upstream, (502, 'GRAPH_FETCH_FAILED', 'Microsoft could not resolve the linked meeting. Retry the session check.'))
    if isinstance(cause, TimeoutError) or isinstance(getattr(cause, 'reason', None), TimeoutError):
        status, code, detail = 504, 'GRAPH_TIMEOUT', 'Microsoft did not respond in time. Retry the session check.'
    payload = {'code': code, 'detail': detail, 'stage': 'meeting-target'}
    if isinstance(upstream, int):
        payload['graphStatus'] = upstream
    headers = getattr(cause, 'headers', None) or {}
    try:
        payload['request_id'] = str(UUID(str(headers.get('request-id', ''))))
    except (ValueError, TypeError, AttributeError):
        pass
    retry = str(headers.get('Retry-After', ''))
    if upstream == 429 and retry.isascii() and retry.isdigit() and len(retry) <= 8:
        payload['retryAfterSeconds'] = int(retry)
        payload['detail'] = f'Microsoft temporarily limited meeting requests. Wait {int(retry)} seconds before checking again.'
    return None, payload, status


def _transcript_collection(path):
    """Complete imported transcript metadata before any content is downloaded.

    Bound work and follow only the same Graph collection. Native/generic callers
    retain their existing fetch policy. An unfinished list is a failed resource,
    never evidence that the first page is a complete transcript.
    """
    from coach_api.shared.infrastructure.graph_client import get_graph_settings, microsoft_graph_request

    root = get_graph_settings()['base_url'].rstrip('/')
    collection = urlsplit(f'{root}/{path.lstrip("/")}')
    seen, rows = set(), {}
    for _ in range(5):
        if path in seen:
            raise RuntimeError('Teams transcript pagination repeated a page.')
        seen.add(path)
        page = microsoft_graph_request('GET', path)
        if not isinstance(page, dict) or not isinstance(page.get('value'), list):
            raise RuntimeError('Teams transcript metadata was incomplete.')
        for row in page['value']:
            if not isinstance(row, dict) or not isinstance(row.get('id'), str) or not row['id'].strip():
                raise RuntimeError('Teams transcript metadata was incomplete.')
            if row['id'] in rows and rows[row['id']] != row:
                raise RuntimeError('Teams transcript metadata changed between pages.')
            rows[row['id']] = row
            if len(rows) > 100:
                raise RuntimeError('Teams transcript metadata exceeded the session check limit.')
        next_link = page.get('@odata.nextLink')
        if not next_link:
            return {'value': list(rows.values())}
        if not isinstance(next_link, str):
            raise RuntimeError('Teams transcript continuation was invalid.')
        try:
            next_page = urlsplit(next_link)
        except ValueError:
            raise RuntimeError('Teams transcript continuation was invalid.') from None
        if (next_page.scheme, next_page.netloc, next_page.path) != (collection.scheme, collection.netloc, collection.path) or next_page.fragment:
            raise RuntimeError('Teams transcript continuation did not match this meeting.')
        # The shared transport prefixes base_url. Retain the opaque query exactly.
        path = next_link[len(root) + 1:]
    raise RuntimeError('Teams transcript metadata exceeded the session check page limit.')


def fetch_verified_review_resources(record, *, native=False):
    """Read the same verified Teams resources for a coach check or a background job."""
    from coach_api.actual_session_resolution import review_meeting_target
    from coach_api.graph_read_budget import graph_read_budget
    from coach_api.migrated_session_scope import meeting_artifacts, validate_attendance_response
    from coach_api.meetings.infrastructure.graph_snapshot import fetch_coach_meeting_graph_snapshot

    identity = {}

    def resolve(current):
        return review_meeting_target(current, identity_out=identity, **({'native': True} if native else {}))

    def transcript_ids(current, _reports, metadata):
        target = identity.get('target')
        if target is None:
            return []
        rows, _ = meeting_artifacts(current, {'artifacts': metadata}, target.online_meeting_id, trusted_fetch=True)
        return [row['graph_artifact_id'] for row in rows if row.get('artifact_type') == 'transcript']

    with graph_read_budget(40):
        snapshot, error, status = fetch_coach_meeting_graph_snapshot(
            record, target_error_handler=_graph_target_failure, transcript_collection_fetcher=_transcript_collection,
            attendance_response_validator=validate_attendance_response, independent_resources=True,
            target_resolver=resolve, transcript_content_selector=transcript_ids)
    return snapshot, error, status, identity.get('target')
