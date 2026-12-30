"""CSRF token and the learner feedback release switches.

Moved from engagement_api/feedback.py unchanged.
"""
from django.conf import settings
from django.http import JsonResponse
from django.middleware.csrf import get_token
from engagement_api.helpers import json_error
from engagement_api.permissions import learner_identity


def csrf_token(request):
    """Issue a same-origin CSRF token for staff and learner feedback writes."""
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    return JsonResponse({'csrfToken': get_token(request)})


def _learner_feedback_disabled(request):
    """Release availability only; record ownership is checked separately."""
    return not (settings.DEBUG or settings.LEARNER_FEEDBACK_ENABLED) and learner_identity(request) is not None


def _learner_feedback_lecture_only(request):
    return (not settings.DEBUG and not settings.LEARNER_NON_LECTURE_FEEDBACK_ENABLED
            and learner_identity(request) is not None)


def _learner_feedback_disabled_response(request, *, form=None, delivery=None):
    if (_learner_feedback_disabled(request)
            or (_learner_feedback_lecture_only(request) and form is not None
                and (form.form_type != 'post_lecture' or delivery is None))):
        return json_error('Feedback is not available.', status=404)
    return None
