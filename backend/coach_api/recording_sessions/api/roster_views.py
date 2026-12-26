"""The coaching recordings learner roster for one coach and period.
"""

import logging
from coach_api.recordings.infrastructure.coach_directory import coaches as _coaches
from datetime import date
from zoneinfo import ZoneInfoNotFoundError

from coach_api.recording_sessions.api.transport import _parameters, _response
from coach_api.recording_sessions.infrastructure.roster_reads import (
    _email,
    _learners,
    _roster_booking,
    _roster_bookings,
    _staff,
)
from django.db import DatabaseError
from django.views.decorators.http import require_GET
from learner_api.constants import ACCESS_COACH, ACCESS_CURRICULUM, ACCESS_SUPER_ADMIN
from login.identity import accesses_for_staff
from login.permissions import require_access

log = logging.getLogger('coach_api.recordings_api')


@require_GET
@require_access(ACCESS_CURRICULUM, ACCESS_COACH)
def coaching_recordings_learners(request):
    """Current caseload and saved LMS booking states; no Graph calls or writes."""
    try:
        range_params = {key: request.GET.get(key, '') for key in ('start', 'end')}
        range_params['timeZone'] = request.GET.get('timeZone', 'Europe/London')
        start, end, zone_name, *_ = _parameters(range_params)
        offset, limit = int(request.GET.get('offset', 0)), int(request.GET.get('limit', 50))
        search = request.GET.get('search', '').strip()
        if offset < 0 or not 1 <= limit <= 100 or len(search) > 100:
            raise ValueError()
        first_day, last_day = date.fromisoformat(range_params['start']), date.fromisoformat(range_params['end'])
    except (TypeError, ValueError, ZoneInfoNotFoundError, OverflowError):
        return _response({'error': 'Choose a valid date range, learner page and search.', 'code': 'invalid_roster_range'}, 400)
    try:
        staff = _staff(request.login_account)
        grants = accesses_for_staff(staff) if staff else frozenset()
        all_access = bool(grants & {ACCESS_CURRICULUM, ACCESS_SUPER_ADMIN})
        if not all_access and ACCESS_COACH not in grants:
            return _response({'error': 'Access denied.', 'code': 'forbidden'}, 403)
        owner = _email(staff.email) if staff else ''
        chosen = _email(request.GET.get('coachEmail'))
        if all_access:
            if not chosen:
                return _response({'error': 'Choose one coach to view their learners.', 'code': 'choose_coach'}, 400)
            coach = next((row for row in _coaches() if row['email'] == chosen), None)
            if coach is None:
                return _response({'error': 'Coach not found.', 'code': 'not_found'}, 404)
        else:
            if not owner or (chosen and chosen != owner):
                return _response({'error': 'Coach not found.', 'code': 'not_found'}, 404)
            coach = {'email': owner, 'name': staff.username or owner}
        owner = coach['email']
        # Ownership comes from the current caseload, never from a client list or a historical booking.
        roster = [row for row in _learners(owner) if _email(row.get('coach_email')) == owner
                  and (not search or search.casefold() in str(row.get('full_name') or '').casefold())]
        page = roster[offset:offset + limit]
        ids = {str(row['id']) for row in page}
        by_learner = {key: [] for key in ids}
        for row in _roster_bookings(owner, [row['id'] for row in page], start, end, first_day, last_day):
            booking = _roster_booking(row, owner=owner, learner_ids=ids, start=start, end=end,
                                      first_day=first_day, last_day=last_day)
            if booking is not None:
                by_learner[str(row['learner_profile_id'])].append(booking)
        return _response({
            'coach': coach, 'scope': 'all' if all_access else 'own', 'source': 'lms',
            'start': range_params['start'], 'end': range_params['end'], 'timeZone': zone_name, 'search': search,
            'learners': [{'id': str(row['id']), 'name': row['full_name'], 'learnerType': row['learner_type'],
                          'bookings': by_learner[str(row['id'])]} for row in page],
            'coverage': {'offset': offset, 'totalLearners': len(roster),
                         'nextOffset': offset + len(page) if offset + len(page) < len(roster) else None},
        })
    except DatabaseError:
        log.warning('Coaching learner roster database lookup failed.')
        return _response({'error': 'Coach learners and saved bookings could not be loaded.',
                          'code': 'coaching_roster_unavailable'}, 503)
