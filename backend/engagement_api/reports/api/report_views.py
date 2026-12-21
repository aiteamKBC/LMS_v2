"""Engagement report endpoint.

Moved from engagement_api/views.py unchanged; views re-exports every name.
"""
from django.http import JsonResponse
from engagement_api.helpers import json_error
from engagement_api.permissions import staff_error
from engagement_api.reports.infrastructure.report_builders import REPORT_BUILDERS


def report_data(request, report_id):
    """Live data for one of the (non-scoreboard) engagement reports.

    The Engagement Scoreboard report is served by the existing
    /learner-analytics/ endpoint directly — it's already the real,
    per-learner engagement computation, so there's no need to duplicate it
    here under a different name.
    """
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    error = staff_error(request)
    if error:
        return error

    builder = REPORT_BUILDERS.get(report_id)
    if builder is None:
        return json_error('Unknown report.', status=404)
    return JsonResponse(builder())
