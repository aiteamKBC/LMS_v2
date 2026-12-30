"""Semantic Case File transport; existing endpoints retain their source rules.

The route always accepts a LearnerProfile ID. Never accept an enrolment ID,
table name or arbitrary upstream URL from the caller.

The section builders now live in ``coach_api/case_file_sections/``:
section_projections (allowed resources and trimmed responses), case_file_context
(one request's profile, source and delegated reads), plan_tabs (learning-plan,
assignments, monthly-focus and OTJH/KSB tabs), overview (the Overview tab) and
header_summary (the header). This module re-exports them and keeps the endpoint.
Tests patch names on ``coach_api.case_file``; forward_attribute_writes passes
those patches on to the moved modules.
"""
from copy import copy
from hashlib import sha256
import json
import logging
import re
from datetime import datetime, timezone  # noqa: F401 - compatibility exports
from math import floor  # noqa: F401 - compatibility exports
from time import perf_counter
from contextvars import copy_context  # noqa: F401 - compatibility exports
from concurrent.futures import ThreadPoolExecutor  # noqa: F401 - compatibility exports
from threading import Lock  # noqa: F401 - compatibility exports

from django.http import JsonResponse, QueryDict  # noqa: F401 - compatibility exports
from django.urls import resolve  # noqa: F401 - compatibility exports
from django.views.decorators.http import require_GET
from django.db.models.functions import Lower, Trim  # noqa: F401 - compatibility exports
from django.db import connections, close_old_connections  # noqa: F401 - compatibility exports
from old_otjh.repository import request_read_scope

from learner_api.models import LearnerProfile, EnrolmentUser  # noqa: F401 - compatibility exports
from learner_api import canonical_learning  # noqa: F401 - compatibility exports
from learner_api.projection_performance import measure_projection
from coach_api.auth import authenticated_coach_email, coach_access_required
from coach_api.withdrawn_visibility import is_withdrawn_programme_status  # noqa: F401 - compatibility exports
from coach_api.selectors.otjh import SOURCE_WINDOW_FIELDS  # noqa: F401 - compatibility exports
from coach_api.case_file_sections.api.section_projections import (  # noqa: F401 - compatibility exports
    RESOURCES,
    project_attendance,
    project_month_focus,
)
from coach_api.case_file_sections.api.case_file_context import (  # noqa: F401 - compatibility exports
    CaseFileContext,
    PROFILE_FIELDS,
    PROFILE_SOURCE_FIELDS,
)
from coach_api.case_file_sections.application.plan_tabs import (  # noqa: F401 - compatibility exports
    build_tab,
    normalize_assignments,
    read_assignment_detail,
    read_plan_detail,
)
from coach_api.case_file_sections.api.overview import (  # noqa: F401 - compatibility exports
    build_overview,
    merge_overview_subjects,
    overview_percent,
    read_overview_learning,
)
from coach_api.case_file_sections.api.header_summary import (  # noqa: F401 - compatibility exports
    build_header_summary,
    canonical_profile_metrics,
    programme_window,
)

log = logging.getLogger("coach_api.case_file")


def case_file_ksb_detail(request, learner_id, code):
    delegated = copy(request)
    delegated.GET = request.GET.copy()
    delegated.GET['code'] = code
    return case_file_section(delegated, learner_id, section='ksb-detail')


def case_file_learning_module(request, learner_id, module_id, week_id=None):
    delegated = copy(request)
    delegated.GET = request.GET.copy()
    delegated.GET['moduleId'] = module_id
    if week_id is not None:
        delegated.GET['weekId'] = week_id
    return case_file_section(delegated, learner_id, section='learning-plan-module')


@coach_access_required
@require_GET
def case_file_section(request, learner_id, section='profile'):
    started = perf_counter()
    response = None
    owner = authenticated_coach_email(request)
    # Stable pseudonymous identity keeps email addresses out of timing logs.
    coach_key = sha256(owner.encode()).hexdigest()[:16]
    context = None
    with request_read_scope(), measure_projection('case-file', kind='coach', learner_id=learner_id, section=section) as measurement:
        try:
            with measurement.stage('identity'):
                context = CaseFileContext(request, learner_id, profile_only=section == 'profile')
            if context.profile is not None:
                with measurement.stage('source'):
                    context.source
            if context.profile is None:
                response = JsonResponse({'detail': 'Learner not found.'}, status=404)
            elif section == 'profile':
                from coach_api.serializers.case_file_profile import serialize_case_file_profile
                response = JsonResponse(serialize_case_file_profile(context.profile, context.source))
            elif section == 'overview' and not request.GET.get('resource'):
                from coach_api.overview_modules import read_overview_module
                try:
                    response = JsonResponse(read_overview_module(context, request.GET['moduleId'])
                        if 'moduleId' in request.GET else build_overview(context))
                except LookupError as error:
                    response = JsonResponse({'detail': str(error)}, status=404)
            elif section in {'learning-plan', 'learning-plan-module'} and not request.GET.get('resource'):
                from coach_api.learning_plan_projection import read_learning_plan, read_journey
                try:
                    payload = read_journey(context, request.GET['moduleId'], request.GET.get('weekId')) if section == 'learning-plan-module' else read_learning_plan(context)
                    response = JsonResponse(payload)
                except LookupError as error:
                    response = JsonResponse({'detail': str(error)}, status=404)
            elif section == 'attendance' and request.GET.get('resource', 'history') == 'history':
                from coach_api.attendance_projection import AttendancePaginationError, read_attendance
                try:
                    response = JsonResponse(read_attendance(context, request.GET))
                except AttendancePaginationError:
                    response = JsonResponse({'detail': 'Invalid attendance pagination.'}, status=400)
            elif section == 'ksb-search':
                from coach_api.otjh_ksb import search_ksb_activities
                response = JsonResponse(search_ksb_activities(context.profile.id, request.GET.get('query', '')))
            elif section == 'weekly-learning':
                from coach_api.weekly_learning import read_weekly_learning
                if request.GET.get('resource'):
                    response = JsonResponse({'detail': 'Weekly Learning uses a compact week projection.'}, status=400)
                else:
                    try:
                        response = JsonResponse(read_weekly_learning(context, request.GET.get('week')))
                    except LookupError as error:
                        response = JsonResponse({'detail': str(error)}, status=404)
            elif section in {'monthly-focus', 'otjh-ksb', 'learning-plan', 'assignments'} and not request.GET.get('resource'):
                month = request.GET.get('month', '')
                if section == 'monthly-focus' and not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', month):
                    response = JsonResponse({'detail': 'A valid month (YYYY-MM) is required.'}, status=400)
                else:
                    response = JsonResponse(build_tab(context, section, month))
            elif section == 'attendance' and not request.GET.get('resource'):
                with measurement.stage('attendance'):
                    response = context.learner_read('history')
            elif section == 'header-summary':
                response = JsonResponse(build_header_summary(context, learner_id))
            elif section == 'ksb-detail':
                from learner_api.aptem_ksb_breakdown import read_learner_breakdown
                code = request.GET.get('code')
                if not code:
                    response = JsonResponse({'detail': 'A KSB code is required.'}, status=400)
                else:
                    payload = read_learner_breakdown(connections['enrolment'], context.profile.enrolment_id, code=code)
                    response = JsonResponse(payload) if payload['rows'] else JsonResponse({'detail': 'KSB not found.'}, status=404)
            elif section == 'next-session':
                response = context.read(f'/coach_api/coach/learners/{learner_id}/next-session')
            elif section == 'reviews':
                from coach_api.case_file_reviews import read_reviews
                with measurement.stage('reviews'):
                    response = JsonResponse(read_reviews(context))
            elif section == 'enrolment-documents':
                with measurement.stage('documents'):
                    response = context.read(f'/coach_api/coach/learners/{learner_id}/enrolment-documents')
            elif section == 'assignments' and request.GET.get('resource') == 'historical':
                # CaseFileContext has already verified this coach owns this learner.
                # Restrict this added projection to the approved Advanced Admin pilot.
                from login.models import AdvancedAdminLearnerScope
                from learner_api.legacy_assignments import classified_rows, classified_submission
                from learner_api.legacy_marking import reviews_for_evidence

                profile = context.profile
                if (context.kind != 'commercial' or not profile.enrolment_id
                        or not profile.aptem_id or not AdvancedAdminLearnerScope.objects.filter(
                            aptem_id=str(profile.aptem_id)).exists()):
                    response = JsonResponse({'items': []})
                else:
                    rows = classified_rows('commercial', profile.enrolment_id)
                    marks = reviews_for_evidence(profile.aptem_id, [row['evidence_id'] for row in rows])
                    response = JsonResponse({'items': [{
                        'id': f"aptem:{profile.aptem_id}:evidence:{row['evidence_id']}",
                        'title': row['evidence_name'],
                        'date': row['activity_date'].isoformat() if row['activity_date'] else None,
                        'sourceStatus': row['evidence_status'],
                        'originalFeedback': classified_submission(row, 'commercial', profile.enrolment_id)['legacyAssignment']['feedbacks'],
                        'lmsReviews': marks.get(int(row['evidence_id']), []),
                    } for row in rows]})
            elif section == 'learning-plan' and request.GET.get('resource') == 'module':
                response = context.learner_read('schedule')
                if response.status_code == 200:
                    payload = json.loads(response.content)
                    module = next((row for row in payload.get('modules', [])
                                   if str(row.get('id')) == request.GET.get('moduleId')), None)
                    response = JsonResponse({'module': module}) if module else JsonResponse({'detail': 'Module not found in this learner plan.'}, status=404)
            elif section == 'monthly-focus' and request.GET.get('resource', 'focus') == 'focus':
                month = request.GET.get('month', '')
                if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', month):
                    response = JsonResponse({'detail': 'A valid month (YYYY-MM) is required.'}, status=400)
                else:
                    response = JsonResponse(build_tab(context, section, month))
            else:
                defaults = {'overview': 'detail', 'monthly-focus': 'schedule',
                            'otjh-ksb': 'breakdown', 'learning-plan': 'schedule',
                            'assignments': 'marking', 'attendance': 'summary'}
                resource = request.GET.get('resource') or defaults.get(section, 'invalid')
                if resource not in RESOURCES.get(section, set()):
                    response = JsonResponse({'detail': 'Unknown Case File resource.'}, status=400)
                else:
                    response = context.learner_read(resource)
                    if section == 'attendance':
                        response = project_attendance(response, history=resource == 'history')
                    elif resource == 'schedule' and response.status_code == 200:
                        payload = json.loads(response.content)
                        payload['modules'] = [{key: value for key, value in module.items()
                                               if key not in {'description', 'learning_outcomes'}}
                                              for module in payload.get('modules', [])]
                        response = JsonResponse(payload)
                    elif resource == 'hours' and response.status_code == 200:
                        payload = json.loads(response.content)
                        fields = {'month', 'actual_hours', 'not_accepted_hours', 'training_plan_target'}
                        response = JsonResponse({
                            'learner': {'planned_end_date': payload.get('learner', {}).get('planned_end_date')},
                            'training_plan_totals': payload.get('training_plan_totals'),
                            'months': [{key: value for key, value in month.items() if key in fields}
                                       for month in payload.get('months', [])],
                        })
            response['Cache-Control'] = 'private, no-store'
            stages = {name: round(seconds * 1000, 2) for stage in [measurement, *(context.stage_measurements if context else [])]
                      for name, seconds in stage.stages.items()}
            response['Server-Timing'] = ', '.join(f'{name};dur={duration}' for name, duration in stages.items())
            response['X-DB-Query-Count'] = str(measurement.query_count + sum(stage.query_count for stage in (context.stage_measurements if context else [])))
            return response
        except Exception:
            log.exception('case_file_section_failed section=%s learner_id=%s', section, learner_id)
            response = JsonResponse({'detail': 'Unable to load this Case File section.'}, status=503)
            response['Cache-Control'] = 'private, no-store'
            return response
        finally:
            log.info('case_file_section %s', {
                'case_file_section': section, 'learner_id': learner_id, 'coach': coach_key,
                'duration_ms': round((perf_counter() - started) * 1000, 2),
                'query_count': measurement.query_count + sum(stage.query_count for stage in (context.stage_measurements if context else [])),
                'response_bytes': len(response.content) if response is not None else 0,
                'cache_hit': False,
            })
            for stage in [measurement, *(context.stage_measurements if context else [])]:
                for name, duration in stage.stages.items():
                    if duration > .5:
                        log.warning('case_file_slow_stage section=%s stage=%s duration_ms=%.2f', section, name, duration * 1000)
            if perf_counter() - started > 2:
                log.warning('case_file_slow_request section=%s duration_ms=%.2f', section, (perf_counter() - started) * 1000)


from coach_api.ai_feedback.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("case_file_sections",))
