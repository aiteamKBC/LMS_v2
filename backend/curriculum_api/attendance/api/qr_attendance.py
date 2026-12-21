"""Public email-only curriculum attendance declarations, independent of attendance credit."""
import hashlib
import ipaddress
import json
import os
from datetime import datetime, time, timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import DatabaseError
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect

from ...attendance.infrastructure import qr_attendance_store as store
from ...attendance.application.qr_lectures import (
    INVALID, AttendanceError, business_day, clean, context, lecture_options, lecture_title, shared_sources,
)

__all__ = [
    'AttendanceError',
    'INVALID',
    'attendance',
    'automatic_selection',
    'best_lectures',
    'business_day',
    'clean',
    'context',
    'effective_assignments',
    'email_value',
    'lecture_options',
    'lecture_title',
    'lookup',
    'normal_placement',
    'other_group_lectures',
    'public_url',
    'response',
    'shared_sources',
    'throttle',
]


def email_value(value):
    if not isinstance(value, str) or not value.strip():
        raise AttendanceError('Enter your registered email address.', 'email_required')
    value = value.strip().lower()
    try:
        validate_email(value)
        if len(value) > 320:
            raise ValidationError('Email too long')
    except ValidationError:
        raise AttendanceError('Enter a valid email address.', 'invalid_email') from None
    return value


def effective_assignments(student, eligible):
    """The eligible modules this learner is assigned to, for suggestions only.

    Read from the normalized plan records through the roster's own rule
    (attendance_membership). No legacy Learning_plan/Training_plan fallback:
    without exactly one linked learner profile nothing is assigned, and the
    learner still chooses any eligible module manually.
    """
    from curriculum_api.attendance.infrastructure.membership_reads import assigned_module_ids_by_profile
    profile_ids = getattr(student, 'profile_ids', None) or set()
    if len(profile_ids) != 1:
        return set()
    profile_id = next(iter(profile_ids))
    return set(assigned_module_ids_by_profile([profile_id], eligible.keys()).get(int(profile_id), set())) & eligible.keys()


def normal_placement(module, placement):
    return all(not placement[key] or module.get(key) == placement[key]
               for key in ('group_id', 'cohort_id'))


def best_lectures(options, eligible, placement):
    """Return every equally best match; sorting is never a tie breaker."""
    ranked = []
    for row in options:
        if not row['dueToday']:
            continue
        normal = normal_placement(eligible[row['moduleId']], placement)
        # An assigned delivery in another group can still be the only lecture
        # today, before or after it runs. Prefer the learner's own placement,
        # but never discard an otherwise eligible same-day alternative.
        rank = (0 if normal else 1) if row['current'] else (2 if normal else 3)
        ranked.append((rank, row))
    best = min((rank for rank, _ in ranked), default=None)
    return [row for rank, row in ranked if rank == best]


def automatic_selection(student, placement, catalog, eligible):
    from learner_api.learning_plan import _parse_day
    assigned = effective_assignments(student, eligible)
    now = timezone.now()
    today = business_day(now)
    options, current_modules = [], []
    for module_id in sorted(assigned):
        module = eligible[module_id]
        try:
            lectures = lecture_options(module_id, catalog, eligible, now=now)
        except AttendanceError:
            # Invalid shared setup must not block other modules or manual reads.
            continue
        options.extend(lectures)
        start, end = _parse_day(module.get('start_date')), _parse_day(module.get('end_date'))
        # Actual occurrences retain holiday-shifted delivery past a stored end.
        # They never fabricate an occurrence or select a merely next/last module.
        ends = [business_day(datetime.fromisoformat(row['endsAt'] or row['startsAt'])) for row in lectures]
        effective_end = max([end, *ends]) if end else None
        if start and effective_end and start <= today <= effective_end:
            current_modules.append(module_id)
    suggestions = best_lectures(options, eligible, placement)
    if suggestions:
        candidates = sorted({row['moduleId'] for row in suggestions})
    else:
        normal = [key for key in current_modules if normal_placement(eligible[key], placement)]
        candidates = normal or current_modules
    module_id = candidates[0] if len(candidates) == 1 else None
    occurrence_id = suggestions[0]['id'] if module_id and len(suggestions) == 1 else None
    # Equal delivery aliases of one shared occurrence must not choose an owner
    # by ID or repeat the same lecture as separate suggestions. Keep the module
    # alternatives; selecting a delivery loads that occurrence exactly once.
    deliveries = {}
    for row in suggestions:
        deliveries.setdefault(row['id'], set()).add(row['moduleId'])
    suggestions = [row for row in suggestions if len(deliveries[row['id']]) == 1]
    return {'suggestions': suggestions, 'moduleCandidates': candidates,
            'selection': {'moduleId': module_id, 'occurrenceId': occurrence_id}}


def other_group_lectures(placement, catalog, eligible, *, now=None):
    """Suggest eligible deliveries from known other groups, never guess placement."""
    from learner_api.alternative_recovery import _module_key

    if not placement['group_id']:
        return []
    now = now or timezone.now()
    today = business_day(now)
    zone = timezone.get_default_timezone()
    start = timezone.make_aware(datetime.combine(today, time.min), zone)
    end = timezone.make_aware(datetime.combine(today + timedelta(days=1), time.min), zone)
    candidates, source_ids = [], set()
    for module_id, module in eligible.items():
        if not module.get('group_id') or module['group_id'] == placement['group_id']:
            continue
        try:
            sources = shared_sources(module_id, catalog)
        except AttendanceError:
            continue
        candidates.append(module_id)
        source_ids.update(sources)
    if not source_ids:
        return []
    occurrences = store.occurrences_between(sorted(source_ids), start, end)
    if not occurrences:
        return []
    components = store.lecture_components(sorted(source_ids))
    result = [row for module_id in candidates
              for row in lecture_options(module_id, catalog, eligible, now=now,
                                         loaded_occurrences=occurrences, loaded_components=components)
              if row['dueToday']]
    matches_by_key = {}
    for module_id, module in eligible.items():
        key = _module_key(module.get('title'))
        if key:
            matches_by_key.setdefault(key, []).append(module_id)
    for row in result:
        row['matchingModuleIds'] = sorted(matches_by_key.get(_module_key(eligible[row['moduleId']].get('title')), []))
    return sorted(result, key=lambda row: (row['startsAt'], row['moduleId'], row['id']))


def lookup(email):
    student, _, placement, catalog, eligible = context(email)
    selection = automatic_selection(student, placement, catalog, eligible)
    return {'modules': [{'id': key, 'title': row['title'], 'group': row.get('group_name') or '',
                         'cohort': row.get('cohort_name') or ''}
                        for key, row in sorted(eligible.items(), key=lambda pair: (pair[1]['title'], pair[0]))],
            **selection, 'otherGroupLectures': other_group_lectures(placement, catalog, eligible)}


def public_url():
    base = (getattr(settings, 'FRONTEND_URL', '') or os.environ.get('FRONTEND_URL', '')).strip().rstrip('/')
    parsed = urlsplit(base)
    local = parsed.hostname in {'localhost', '127.0.0.1', '::1'}
    try:
        local = local or ipaddress.ip_address(parsed.hostname or '').is_loopback
    except ValueError:
        pass
    if (parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or (not settings.DEBUG and (local or parsed.scheme != 'https'))):
        raise AttendanceError('The attendance link is not configured. Please contact the college.', 'not_configured', 503)
    return base + '/qr-attendance'


def throttle(request, email=''):
    from login.security import client_ip
    # Existing proxy trust policy; never trust an arbitrary forwarded header.
    # A generous IP ceiling accommodates a class sharing the college network.
    limits = [('email', email, 30, 60)] if email else [('ip', client_ip(request) or '', 3000, 300)]
    for kind, identity, maximum, seconds in limits:
        digest = hashlib.sha256(identity.encode()).hexdigest()
        key = f'qr-attendance:{kind}:{digest}'
        try:
            if cache.add(key, 1, timeout=seconds):
                count = 1
            else:
                try:
                    count = cache.incr(key)
                except ValueError:
                    if not cache.add(key, 1, timeout=seconds):
                        raise AttendanceError('Please try again shortly.', 'temporarily_unavailable', 503)
                    count = 1
        except AttendanceError:
            raise
        except Exception:
            raise AttendanceError('Please try again shortly.', 'temporarily_unavailable', 503) from None
        if count > maximum:
            raise AttendanceError('Too many attempts. Please try again shortly.', 'rate_limited', 429)


def response(body, status=200):
    result = JsonResponse(body, status=status)
    result['Cache-Control'] = 'private, no-store'
    result['Referrer-Policy'] = 'no-referrer'
    if status == 429:
        result['Retry-After'] = '300'
    return result


@csrf_protect
def attendance(request):
    try:
        if request.method == 'GET':
            return response({'csrfToken': get_token(request), 'url': public_url(),
                             'timeZone': settings.TIME_ZONE, 'serverNow': timezone.now().isoformat()})
        if request.method != 'POST':
            return response({'error': 'Method not allowed.', 'code': 'method_not_allowed'}, 405)
        throttle(request)
        if len(request.body) > 4096:
            raise AttendanceError('The request is too large.', 'invalid_request', 413)
        try:
            payload = json.loads(request.body)
        except (ValueError, UnicodeDecodeError):
            raise AttendanceError('Check the form and try again.', 'invalid_request') from None
        if not isinstance(payload, dict):
            raise AttendanceError('Check the form and try again.', 'invalid_request')
        email = email_value(payload.get('email'))
        throttle(request, email)
        action = payload.get('action')
        if action == 'lookup':
            return response(lookup(email))
        module_id = clean(payload.get('moduleId'))
        if not module_id or len(module_id) > 128:
            raise AttendanceError('Choose a module.', 'invalid_module')
        if action == 'lectures':
            _, _, placement, catalog, eligible = context(email)
            lectures = lecture_options(module_id, catalog, eligible)
            suggestions = best_lectures(lectures, eligible, placement)
            return response({'lectures': lectures,
                             'suggestedOccurrenceId': suggestions[0]['id'] if len(suggestions) == 1 else None})
        if action == 'confirm':
            occurrence_id = clean(payload.get('occurrenceId'))
            if not occurrence_id or len(occurrence_id) > 128:
                raise AttendanceError('Choose a lecture.', 'invalid_lecture')
            created, confirmed_at = store.confirm(email, module_id, occurrence_id)
            return response({'recorded': True, 'alreadyRecorded': not created,
                             'confirmedAt': confirmed_at.isoformat(),
                             'message': 'Attendance confirmed successfully.' if created else 'Your attendance has already been recorded.'},
                            201 if created else 200)
        raise AttendanceError('Check the form and try again.', 'invalid_request')
    except AttendanceError as error:
        return response({'error': str(error), 'code': error.code}, error.status)
    except (DatabaseError, RuntimeError):
        return response({'error': 'Attendance is temporarily unavailable. Please try again.',
                         'code': 'temporarily_unavailable'}, 503)
