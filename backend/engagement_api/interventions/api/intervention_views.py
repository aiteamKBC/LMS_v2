"""Attendance intervention endpoints.

Moved from engagement_api/views.py unchanged; views re-exports every name.
"""
from datetime import datetime, timezone

from django.http import JsonResponse
from engagement_api.helpers import json_body, json_error, require_fields
from engagement_api.interventions.domain.intervention_values import intervention_to_dict
from engagement_api.models import AttendanceIntervention
from engagement_api.permissions import actor_name, require_staff


@require_staff
def attendance_interventions_collection(request):
    """What the attendance-risk page's "Take Action" button writes to."""
    if request.method == 'GET':
        interventions = AttendanceIntervention.objects.all().order_by('-created_at')
        learner_id = request.GET.get('learnerId')
        if learner_id:
            interventions = interventions.filter(enrolment_id=learner_id)
        return JsonResponse({'interventions': [intervention_to_dict(i) for i in interventions]})

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    missing = require_fields(payload, ['learnerId', 'learnerName', 'action'])
    if missing:
        return json_error('Missing required fields.', fields=missing)

    intervention = AttendanceIntervention.objects.create(
        enrolment_id=str(payload['learnerId']),
        learner_name=payload['learnerName'],
        action=payload['action'],
        employer_notified=bool(payload.get('employerNotified', False)),
        intervention_date=payload.get('interventionDate') or None,
        created_by=actor_name(request),
    )
    return JsonResponse({'created': True, 'intervention': intervention_to_dict(intervention)}, status=201)


@require_staff
def attendance_intervention_detail(request, pk):
    try:
        intervention = AttendanceIntervention.objects.get(pk=pk)
    except AttendanceIntervention.DoesNotExist:
        return json_error('Intervention not found.', status=404)

    if request.method != 'PATCH':
        return json_error('Method not allowed.', status=405)

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    if payload.get('resolved') and not intervention.resolved:
        intervention.resolved = True
        intervention.resolved_at = datetime.now(timezone.utc)
    for field in ('action', 'employerNotified', 'interventionDate'):
        if field in payload:
            setattr(
                intervention,
                {'employerNotified': 'employer_notified', 'interventionDate': 'intervention_date'}.get(field, field),
                payload[field],
            )
    intervention.save()
    return JsonResponse({'intervention': intervention_to_dict(intervention)})
