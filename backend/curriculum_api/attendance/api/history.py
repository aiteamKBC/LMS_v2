"""Existing KBC history HTTP contracts, composed with concrete read capabilities."""
import re
from datetime import date

import psycopg
from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.http import require_GET

from curriculum_api.attendance.application import history_queries as queries
from curriculum_api.attendance.infrastructure import kbc_reads as reader


def _parse_month(value):
    value = str(value or '').strip()
    if len(value) != 7 or value[4] != '-':
        raise ValueError('Choose a valid attendance month.')
    try:
        first = date.fromisoformat(f'{value}-01')
        following = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    except ValueError as exc:
        raise ValueError('Choose a valid attendance month.') from exc
    return first, following


def _with_warnings(payload, warning):
    try:
        payload = queries.enrich_records(payload, reader=reader)
    except DatabaseError:
        return JsonResponse({'error': 'Recording attendance could not be read. Please try again.'}, status=503)
    response = JsonResponse({**payload, 'warnings': [warning] if warning else []})
    response['Cache-Control'] = 'private, no-store'
    return response


@require_GET
def bulk_attendance_day_learners(request):
    value = str(request.GET.get('date') or '').strip()
    try:
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            raise ValueError
        session_date = date.fromisoformat(value)
    except ValueError:
        return JsonResponse({'error': 'Choose a valid attendance date.'}, status=400)
    try:
        learner_ids = queries.day_members(session_date, reader=reader)
    except queries.KbcNotConfigured:
        return JsonResponse({'error': 'KBC attendance is not configured.'}, status=503)
    except (psycopg.Error, DatabaseError):
        return JsonResponse({'error': 'Unable to load attendance for this date. Please try again.'}, status=503)
    return _with_warnings({'date': value, 'learnerIds': sorted(learner_ids)}, None)


@require_GET
def bulk_attendance_kbc_month_records(request):
    try:
        first, following = _parse_month(request.GET.get('month'))
        raw_ids = str(request.GET.get('learner_ids') or '').split(',')
        learner_ids = [value.strip() for value in raw_ids if value.strip()]
        if len(learner_ids) > 1000 or any(not re.fullmatch(r'\d{1,20}', value) for value in learner_ids):
            raise ValueError('The selected learners are invalid.')
        payload, warning = queries.month_records(first, following, learner_ids, reader=reader)
        return _with_warnings(payload, warning)
    except queries.KbcNotConfigured:
        return JsonResponse({'error': 'KBC attendance is not configured.'}, status=503)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    except (psycopg.Error, DatabaseError):
        return JsonResponse({'error': 'Unable to load monthly KBC attendance. Please try again.'}, status=503)


@require_GET
def bulk_attendance_kbc_recent(request):
    live_only = request.GET.get('source') == 'live'
    learner_ids = None
    if 'learner_ids' in request.GET:
        learner_ids = sorted({
            value.strip() for value in str(request.GET.get('learner_ids') or '').split(',') if value.strip()
        })
        if len(learner_ids) > 1000 or any(not re.fullmatch(r'\d{1,20}', value) for value in learner_ids):
            return JsonResponse({'error': 'The selected learners are invalid.'}, status=400)
        if not learner_ids:
            return _with_warnings({'recent': {}}, None)
    try:
        payload, warning = queries.recent_records(learner_ids, live_only, reader=reader)
    except queries.KbcNotConfigured:
        return JsonResponse({'error': 'KBC attendance is not configured.'}, status=503)
    except queries.KbcReadUnavailable:
        return JsonResponse({'error': 'Unable to load recent KBC attendance. Please try again.'}, status=503)
    return _with_warnings(payload, warning)


@require_GET
def bulk_attendance_kbc_history(request):
    learner_id = request.GET.get('learner_id', '').strip()
    if not re.fullmatch(r'\d{1,20}', learner_id):
        return JsonResponse({'error': 'A valid learner is required.'}, status=400)
    learner_email = request.GET.get('learner_email', '').strip().lower()
    if len(learner_email) > 320 or (learner_email and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', learner_email)):
        return JsonResponse({'error': 'The learner email is invalid.'}, status=400)
    live_only = request.GET.get('source') == 'live'
    try:
        payload, warning = queries.history_records(learner_id, learner_email, live_only, reader=reader)
    except queries.KbcNotConfigured:
        return JsonResponse({'error': 'KBC attendance is not configured.'}, status=503)
    except queries.KbcReadUnavailable:
        return JsonResponse({'error': 'Unable to load KBC attendance history. Please try again.'}, status=503)
    return _with_warnings(payload, warning)
