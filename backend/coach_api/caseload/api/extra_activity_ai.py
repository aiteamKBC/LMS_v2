"""On-demand AI drafts for one owned native Extra Activity; no record writes."""
from django.db import connections
from django.http import JsonResponse

from learner_api.extra_activity_store import serialise_submission
from old_otjh.service import ServiceError
from coach_api import ai_marking, extra_activities
from coach_api.auth import read_only_view
from coach_api.marking_parts import PART_ASSIGNMENT, part_sections, sections_text


def _submission(activity_id, coach_email):
    with connections['enrolment'].cursor() as cursor:
        row = extra_activities._owned_activity(cursor, activity_id, coach_email, for_ai=True)
    if not row or row['status'] == 'draft':
        raise ServiceError('Extra Activity not found.', 'not_found', 404)

    saved = serialise_submission(row)
    # Reuse the displayed assignment/evidence/KSB answers, including the newer
    # whatYouLearned/assignmentAnswer fields. Never trust identity or a monthly
    # report override from the submitted JSON document.
    writing = sections_text(part_sections(saved, PART_ASSIGNMENT))
    if saved.get('learningReflection'):
        writing += '\n\nLearning reflection:\n' + str(saved['learningReflection'])
    return {
        'id': str(row['id']),
        'learnerId': str(row['enrolment_id']),
        'learnerKind': row['learner_kind'],
        'learner': row['learner_name'],
        'programme': row.get('programme') or '',
        'activityId': f"extra:{row['id']}",
        'activityType': 'extra_activity',
        'activityTitle': saved['activityTitle'],
        'learningReflection': writing,
        'actualTimeHours': saved['actualTimeHours'],
        **{key: saved.get(key) for key in (
            'ksbExplanations', 'applicationType', 'applicationText',
            'selectedBenefits', 'benefitExplanation',
        )},
    }


@extra_activities.endpoint
@read_only_view
def activity_ai_prompt(request, activity_id):
    if request.method != 'GET':
        return JsonResponse({'detail': 'Method not allowed.'}, status=405, headers={'Allow': 'GET'})
    return ai_marking.marking_prompt_response(_submission(activity_id, request.coach_email))


@extra_activities.endpoint
@read_only_view
def activity_ai_feedback(request, activity_id):
    if request.method != 'POST':
        return JsonResponse({'detail': 'Method not allowed.'}, status=405, headers={'Allow': 'POST'})
    return ai_marking.marking_feedback_response(request, _submission(activity_id, request.coach_email))
