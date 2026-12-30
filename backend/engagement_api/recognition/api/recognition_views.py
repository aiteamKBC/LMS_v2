"""Recognition list, create, update and delete endpoints.

Moved from engagement_api/views.py unchanged; views re-exports every name.
"""
from django.http import JsonResponse
from engagement_api.helpers import json_body, json_error, require_fields
from engagement_api.models import PointsRule, Recognition
from engagement_api.permissions import (
    actor_name,
    learner_read_scope,
    require_self_or_staff,
    staff_error,
)
from engagement_api.recognition.domain.recognition_values import recognition_to_dict
from engagement_api.services import grant_points


def recognitions_collection(request):
    if request.method == 'GET':
        learner_id, error = learner_read_scope(request)
        if error:
            return error
        recognitions = Recognition.objects.all().order_by('-awarded_at')
        if learner_id:
            recognitions = recognitions.filter(enrolment_id=learner_id)
        return JsonResponse({'recognitions': [recognition_to_dict(r) for r in recognitions]})

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    error = staff_error(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    missing = require_fields(payload, [
        'learnerId', 'learnerName', 'programmeCode', 'programme', 'cohort',
        'type', 'title', 'description',
    ])
    if missing:
        return json_error('Missing required fields.', fields=missing)

    if payload['type'] not in dict(Recognition.TYPE_CHOICES):
        return json_error('Invalid type.', status=400)

    recognition_points = max(0, int(payload.get('points') or 0))
    recognition = Recognition.objects.create(
        enrolment_id=str(payload['learnerId']),
        learner_name=payload['learnerName'],
        avatar_img=payload.get('avatarImg'),
        programme_code=payload['programmeCode'],
        programme=payload['programme'],
        cohort=payload['cohort'],
        type=payload['type'],
        title=payload['title'],
        description=payload['description'],
        awarded_by=actor_name(request),
        category=payload.get('category', ''),
        points=recognition_points,
        is_public=bool(payload.get('public', True)),
    )
    if recognition_points > 0:
        # Recognition points are real spendable currency, not a cosmetic
        # "+N points" label — grant them the same way every other source
        # does. A points-granting failure must never block the recognition
        # itself, so this is best-effort like the progress hooks.
        try:
            grant_points(
                'recognition_awarded', recognition.enrolment_id, recognition.learner_name,
                points=recognition_points,
                event_reference=f'recognition:{recognition.id}',
                awarded_by=recognition.awarded_by,
                source_type='recognition',
                source_id=str(recognition.id),
            )
        except PointsRule.DoesNotExist:
            pass
    return JsonResponse({'created': True, 'recognition': recognition_to_dict(recognition)}, status=201)


def recognition_detail(request, pk):
    try:
        recognition = Recognition.objects.get(pk=pk)
    except Recognition.DoesNotExist:
        return json_error('Recognition not found.', status=404)

    if request.method == 'GET':
        error = require_self_or_staff(request, recognition.enrolment_id)
        if error:
            return error
        return JsonResponse({'recognition': recognition_to_dict(recognition)})

    if request.method != 'PATCH':
        return json_error('Method not allowed.', status=405)

    error = staff_error(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    direct_fields = ['title', 'description', 'category', 'points']
    for field in direct_fields:
        if field in payload:
            setattr(recognition, field, payload[field])
    if 'public' in payload:
        recognition.is_public = bool(payload['public'])

    recognition.save()
    return JsonResponse({'recognition': recognition_to_dict(recognition)})
