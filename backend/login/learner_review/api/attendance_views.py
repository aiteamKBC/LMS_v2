"""A scoped learner's attendance and lecture workspace.

Moved from login/advanced_admin.py unchanged.
"""
from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from learner_api.constants import ACCESS_ADVANCED_ADMIN
from learner_api.models import EnrolmentUser
from login.learner_review.infrastructure.learner_scope import _profile_in_scope
from login.permissions import require_access


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_attendance(request, profile_id):
    """The existing AiTeamKBC register history for one approved Aptem ID."""
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    from learner_api.attendance import fetch_kbc_attendance_rows
    try:
        rows = fetch_kbc_attendance_rows(
            aptem_id=profile.aptem_id, learner_id=profile.id,
            learner_name=profile.full_name, learner_email=profile.email,
        )
    except (DatabaseError, RuntimeError, OSError):
        return JsonResponse({'error': 'Attendance source is unavailable.'}, status=503)
    return JsonResponse({'items': [
        {'date': row['session_date'].isoformat() if row['session_date'] else None,
         'status': row['attendance_status'], 'title': row['session_title'],
         'module': row['module_title'], 'sessionId': row['session_id'],
         'source': 'kbc_attendance'}
        for row in rows
    ]})


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_lecture_workspace(request, profile_id):
    """Read the scoped learner's lecture workspace without learner actions or links."""
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    if profile.enrolment_id is None:
        return JsonResponse({'error': 'Learner LMS link is unavailable.'}, status=409)

    import psycopg
    from learner_api.attendance_lectures import ATTENDANCE_SOURCE_FIELDS, read_workspace

    try:
        source = (EnrolmentUser.all_learners.only(*ATTENDANCE_SOURCE_FIELDS)
                  .filter(pk=profile.enrolment_id).first())
        if source is None:
            return JsonResponse({'error': 'Learner LMS link is unavailable.'}, status=409)
        workspace = read_workspace(source, 'commercial')
    except (DatabaseError, psycopg.Error, RuntimeError, ValueError, OSError):
        return JsonResponse({'error': 'Lecture workspace is unavailable.'}, status=503)

    lecture_fields = (
        'id', 'sessionId', 'date', 'title', 'moduleId', 'module', 'source',
        'startTime', 'endTime', 'durationMinutes', 'tutor', 'coach',
        'contentSummary', 'ksbs', 'status', 'catchupStatus',
    )
    activity_fields = ('id', 'title', 'type', 'completed')
    lectures = [{**{key: lecture.get(key) for key in lecture_fields},
                 'activities': [{key: activity.get(key) for key in activity_fields}
                                for activity in lecture.get('activities') or []]}
                for lecture in workspace['lectures']]
    mode = workspace['mode']
    response = JsonResponse({
        'lectures': lectures,
        'modules': workspace['modules'],
        'mode': {key: mode.get(key) for key in (
            'available', 'mode', 'requestedMode', 'status',
            'plannedLiveHours', 'plannedRecordedHours',
        )},
        'recentActivity': workspace['recentActivity'],
        'timeZone': workspace['timeZone'],
    })
    response['Cache-Control'] = 'private, no-store'
    return response
