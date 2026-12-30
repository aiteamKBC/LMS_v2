"""Per-enrolment presentation preferences. Never a curriculum/completion rule."""
import json
import logging

from django.db import DatabaseError, connections, transaction
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from login.permissions import require_role

from .response_cache import bump_learner

log = logging.getLogger(__name__)
TABLE = '"Learner".presentation_settings'


def settings_available(cursor):
    connection = connections['enrolment']
    if connection.vendor == 'postgresql':
        cursor.execute("SELECT to_regclass('\"Learner\".presentation_settings') IS NOT NULL")
    else:
        cursor.execute("SELECT EXISTS(SELECT 1 FROM Learner.sqlite_master WHERE name='presentation_settings')")
    return bool(cursor.fetchone()[0])


def required_only(learner_id):
    # No preference cache: every presentation request observes the saved policy,
    # including a hit in the expensive, unfiltered learner-response cache.
    with connections['enrolment'].cursor() as cursor:
        if not settings_available(cursor):
            return False  # backwards-compatible code rollout before the migration
        cursor.execute(f'SELECT required_activities_only FROM {TABLE} WHERE enrolment_id=%s', [learner_id])
        row = cursor.fetchone()
    return bool(row and row[0])


@require_role('admin')
@require_http_methods(['GET', 'PUT'])
@csrf_protect
def learner_presentation_settings(request, pk):
    from .models import EnrolmentUser
    try:
        learner = EnrolmentUser.all_learners.only('id', 'learner_type').filter(pk=pk).first()
        if learner is None:
            return JsonResponse({'error': 'Learner not found.'}, status=404)
        if request.method == 'PUT':
            try:
                body = json.loads(request.body)
            except (ValueError, UnicodeDecodeError):
                return JsonResponse({'error': 'Invalid JSON.'}, status=400)
            if not isinstance(body, dict) or set(body) != {'showRequiredActivitiesOnly'} or type(body['showRequiredActivitiesOnly']) is not bool:
                return JsonResponse({'error': 'showRequiredActivitiesOnly must be a boolean.'}, status=400)
            enabled = body['showRequiredActivitiesOnly']
            with transaction.atomic(using='enrolment'), connections['enrolment'].cursor() as cursor:
                if not settings_available(cursor):
                    return JsonResponse({'error': 'Learner presentation settings require the database migration.'}, status=503)
                cursor.execute(f'''INSERT INTO {TABLE}
                    (enrolment_id, required_activities_only, updated_by, updated_at)
                    VALUES (%s,%s,%s,CURRENT_TIMESTAMP)
                    ON CONFLICT (enrolment_id) DO UPDATE SET
                      required_activities_only=excluded.required_activities_only,
                      updated_by=excluded.updated_by, updated_at=CURRENT_TIMESTAMP''',
                    [pk, enabled, request.login_account.pk])
                transaction.on_commit(lambda: [bump_learner(kind, pk) for kind in ('commercial', 'apprenticeship')], using='enrolment')
        else:
            enabled = required_only(pk)
        response = JsonResponse({'learnerId': str(pk), 'showRequiredActivitiesOnly': enabled, 'csrfToken': get_token(request)})
    except DatabaseError:
        log.exception('Learner presentation settings unavailable')
        response = JsonResponse({'error': 'Could not load or save learner presentation settings. Please try again.'}, status=503)
    response['Cache-Control'] = 'private, no-store'
    return response
