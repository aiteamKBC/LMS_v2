"""Presentation of an already-assigned weekly poster; no reads or writes here."""
import re
from urllib.parse import urlsplit
from .presentation_json import presentation_object
from .risk_studio import risk_poster_url_matches

# Owner-verified physical mapping. Never substitute a source/copy ID.
REVIEWED_POSTERS = {
    ('MOD-20260916132543446957B40D238B7516', 'WEEK-20260916132544534611EDW',
     'COMP-202610010825092534057BF50CE2B7A2'),
    ('MOD-KBC-PMP-M01-SMR', 'WEEK-KBC-PMP-M01-W09', 'COMP-M01-W09-POSTER'),
}


def poster_fields(module_id, week_id, component_id, metadata, resources):
    role = metadata.get('sourceContentType')
    reviewed = (module_id, week_id, component_id) in REVIEWED_POSTERS
    risk = metadata.get('studio', {}).get('weeklyRole') == 'poster' and not role
    if role != 'poster' and (role or not reviewed) and not risk:
        return {}
    if (metadata.get('pointNumber') or 0) > 0 or metadata.get('sourceReadingComponentIds'):
        return {}
    # Resolve the same author-selected resource as the canonical activity.
    from .learner_detail import _component_resource_url
    url = _component_resource_url(presentation_object(resources))
    if role != 'poster' and (role or not reviewed):
        if not risk_poster_url_matches(module_id, metadata, url, component_id=component_id):
            return {}
    return _document_fields(url)


def weekly_cover_fields(module_id, week_id, settings):
    """An explicitly scoped decorative cover, separate from activity content."""
    cover = presentation_object(presentation_object(settings).get('studioWeekCover'))
    if cover.get('moduleId') != module_id or cover.get('weekId') != week_id:
        return {}
    document = _document_fields(cover.get('url'))
    title = cover.get('title')
    if not document or not isinstance(title, str) or not 0 < len(title) <= 180:
        return {}
    return {**document, 'title': title}


def _document_fields(url):
    if not isinstance(url, str):
        return {}
    try:
        parsed = urlsplit(url)
    except ValueError:
        return {}
    if not parsed.path.lower().endswith('.pdf') or not (
        url.startswith('/curriculum_api/curriculum/uploads/')
        or parsed.scheme == 'https' and parsed.netloc
    ):
        return {}
    # The migration creates version-specific destinations from source ETag /
    # content digest. This is a URL version, not an invented content checksum.
    match = re.fullmatch(r'/curriculum_api/curriculum/uploads/_wordpress_files/([0-9a-f]{64})/[^/]+\.pdf', parsed.path, re.I)
    version = match.group(1) if match and not parsed.query and not parsed.netloc else None
    return {'url': url, 'version': version}
