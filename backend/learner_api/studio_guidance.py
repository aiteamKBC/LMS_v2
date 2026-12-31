"""Small, read-only guidance projection; no progress or activity engines."""
from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from login.permissions import learner_self_or_staff
from old_otjh.service import ServiceError
from curriculum_api.week_visibility import visible_child_sql, visible_week_sql
from . import canonical_learning
from .learner_detail import (_component_files, _component_resource_url,
                             _video_url_from_settings, component_audio_url)
from .presentation_json import presentation_object
from .weekly_presentation import studio_fields


RESOURCE_KEYS = ('resourceUrl', 'presentationUrl', 'externalUrl', 'fileUrl', 'uploadedFileUrl', 'url',
                 'sourceType', 'powerpointSource', 'readingSource', 'uploadSource', 'componentFiles',
                 'fileName', 'uploadedFileName', 'assignmentFileName', 'assignmentFileUrl',
                 'videoUrl', 'embedCode', 'alternativeYouTubeUrl', 'podcastUrl', 'audioUrl',
                 'navigationOnly', 'legacySettings')


def resource_fields(settings, component_type):
    resource = _component_resource_url(settings) or settings.get('assignmentFileUrl') or None
    name = settings.get('fileName') or settings.get('uploadedFileName') or settings.get('assignmentFileName') or None
    return dict(resourceUrl=resource, videoUrl=_video_url_from_settings(settings),
                alternativeYouTubeUrl=settings.get('alternativeYouTubeUrl') or None,
                audioUrl=component_audio_url(settings, component_type), fileName=name,
                files=_component_files(settings, resource, name))


def read_guidance(kind, pk, module_id, week_id, component_ids):
    owner = canonical_learning.require_profile(pk)
    if kind not in ('commercial', 'apprenticeship') or owner['learner_type'] != kind:
        raise ServiceError('Learner not found.', 'not_found', 404)
    resource_sql = ','.join(f"'{key}',c.settings_json->'{key}'" for key in RESOURCE_KEYS)
    # Detect ambiguous placements before narrowing to the requested week. Only
    # components returned by Production's assigned-week reader can supply URLs.
    from .studio_scope import assigned_component_ids
    assigned = assigned_component_ids(kind, pk, module_id, week_id)
    rows = canonical_learning.query(f'''SELECT c.id,c.type,c.title,
        CASE WHEN c.id=ANY(%s) THEN c.description ELSE NULL END AS description,
        CASE WHEN c.id=ANY(%s) THEN c.settings_json
             ELSE jsonb_build_object({resource_sql}) END AS settings
        FROM curriculum.components c JOIN curriculum.weeks w ON w.id=c.week_id
        WHERE c.module_catalogue_id=%s AND c.week_id=%s AND c.id=ANY(%s)
          AND w.module_catalogue_id=c.module_catalogue_id
          AND {visible_child_sql('c')} AND {visible_week_sql('w')}
        ORDER BY c.display_order,c.id''', [component_ids, component_ids, module_id, week_id, assigned])
    requested = set(component_ids)
    components, resource_urls = [], set()
    for row in rows:
        settings = presentation_object(row['settings'])
        guide = studio_fields(settings, row['title']).get('studio', {}).get('navigationOnly') is True
        resources = resource_fields(settings, row['type'])
        if not guide:
            resource_urls.update(url for url in (resources['resourceUrl'], resources['videoUrl'],
                resources['alternativeYouTubeUrl'], resources['audioUrl'],
                *(f['url'] for f in resources['files'])) if isinstance(url, str) and url)
        elif row['id'] in requested:
            components.append(dict(componentId=row['id'], moduleId=module_id, weekId=week_id,
                contentHtml=settings.get('readingContent') or None,
                description=row['description'], **resources))
    if {row['componentId'] for row in components} != requested:
        raise ServiceError('The assigned guidance could not be loaded or verified.', 'not_found', 404)
    return dict(id=str(pk), moduleId=module_id, weekId=week_id,
                components=components, resourceUrls=sorted(resource_urls))


@require_GET
@learner_self_or_staff(kwarg='pk')
def studio_guidance(request, kind, pk):
    module_id, week_id = request.GET.get('moduleId', ''), request.GET.get('weekId', '')
    ids = request.GET.getlist('componentId')
    if not module_id or not week_id or max(len(module_id), len(week_id)) > 180 or not 1 <= len(ids) <= 20 or any(not cid or len(cid) > 180 for cid in ids):
        return JsonResponse({'error': 'Choose assigned week guidance.'}, status=400)
    try:
        response = JsonResponse(read_guidance(kind, pk, module_id, week_id, list(dict.fromkeys(ids))))
    except ServiceError as exc:
        response = JsonResponse({'error': str(exc)}, status=exc.status)
    except DatabaseError:
        response = JsonResponse({'error': 'Guidance could not be loaded. Please try again.'}, status=503)
    response['Cache-Control'] = 'private, no-store'
    return response
