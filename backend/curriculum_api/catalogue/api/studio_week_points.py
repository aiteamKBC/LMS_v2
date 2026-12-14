"""Curriculum Admin's separate Studio presentation configuration endpoint."""
import json
from django.db import DatabaseError, transaction
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_http_methods
from login.permissions import require_access
from curriculum_api.catalogue.infrastructure.studio_week_points import active_components, read_configurations, save_configuration
from .web_week_points import RevisionConflict


@require_http_methods(['GET', 'PUT'])
@require_access('curriculum')
@ensure_csrf_cookie
@csrf_protect
def studio_week_points(request, module_id, week_id):
    from curriculum_api.module_hours import stored_module
    from curriculum_api import views
    try:
        resolved = stored_module(module_id)
        if not resolved:
            return JsonResponse({'error': 'Module not found.'}, status=404)
        module_id, module = resolved
        with transaction.atomic():
            if request.method == 'PUT':
                views.lock_module_structure_row(module_id)
                module = views.authoring_module_exists(module_id)
                if not module:
                    return JsonResponse({'error': 'Module not found.'}, status=404)
                archived = views.archived_programme_module_edit_error(module,
                    title=module.get('title'),programme_id=module.get('programme_id'),programme_name=module.get('programme_name',''))
                if archived is not None:
                    return archived
                payload = json.loads(request.body)
                if not isinstance(payload,dict) or set(payload) != {'points','expectedRevision'}:
                    raise ValueError('Supply Studio Points and their expected revision.')
                save_configuration(module_id,week_id,payload['points'],payload['expectedRevision'],request.login_account.id)
            components = active_components(module_id,week_id)
            saved = read_configurations([week_id]).get(week_id)
        response = JsonResponse({'moduleId':module_id,'weekId':week_id,
            'points':saved['points'] if saved else [],'revision':saved['revision'] if saved else 0,
            'editorId':str(request.login_account.id),'csrfToken':get_token(request),'activities':components})
        response['Cache-Control'] = 'private, no-store'
        return response
    except (ValueError, UnicodeDecodeError) as exc:
        return JsonResponse({'error':str(exc)},status=400)
    except RevisionConflict:
        return JsonResponse({'error':'Someone else changed these Studio Points. Reload before saving.'},status=409)
    except DatabaseError:
        return JsonResponse({'error':'Studio Points are unavailable. Check the Studio Points migration and retry.'},status=503)
