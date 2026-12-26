"""Who may open a coaching session, checked again on every request, and the saved evidence
they may see for it.
"""

from coach_api.models import CoachCalendarEvent
from coach_api.recordings.infrastructure.coach_directory import coaches as _coaches
from coach_api.recordings.infrastructure.recordings_calendar_media import (
    calendar_record,
    read_reference,
)
from coach_api.recordings.infrastructure.recordings_evidence import saved_evidence
from coach_api.recordings.infrastructure.recordings_saved_evidence import empty_evidence
from coach_api.recordings_calendar import FAMILIES

from coach_api.recording_sessions.api.transport import _response
from coach_api.recording_sessions.infrastructure.roster_reads import _email, _learners, _staff
from django.core import signing
from django.db import DatabaseError
from django.db.models import OuterRef, Subquery
from django.db.models.functions import Lower, Trim
from learner_api.constants import ACCESS_COACH, ACCESS_CURRICULUM, ACCESS_SUPER_ADMIN
from learner_api.models import EnrolmentUser, LearnerProfile
from login.identity import accesses_for_staff


def _authorised_record(request):
    if request.GET.get('reference'):
        try:
            context = read_reference(request.GET['reference'])
        except (signing.BadSignature, KeyError, TypeError, ValueError):
            return None, _response({'error': 'Refresh the calendar to renew this meeting reference.', 'code': 'invalid_calendar_reference'}, 400)
        try:
            staff = _staff(request.login_account)
            grants = accesses_for_staff(staff) if staff else frozenset()
            all_access = bool(grants & {ACCESS_CURRICULUM, ACCESS_SUPER_ADMIN})
            if not all_access and ACCESS_COACH not in grants:
                return None, _response({'error': 'Access denied.', 'code': 'forbidden'}, 403)
            allowed = context['owner'] in {row['email'] for row in _coaches()} if all_access else context['owner'] == _email(staff.email)
            record = calendar_record(context)
            supplied = request.GET.get('eventKey')
            if not allowed or (supplied and supplied != record.event_key):
                return None, _response({'error': 'Session not found.', 'code': 'not_found'}, 404)
            record.recording_reference = request.GET['reference']
            return record, None
        except DatabaseError:
            return None, _response({'error': 'Session could not be loaded.', 'code': 'session_unavailable'}, 503)
    key = request.GET.get('eventKey', '').strip()
    if not key or len(key) > 255:
        return None, _response({'error': 'Choose a coaching session.', 'code': 'invalid_session'}, 400)
    try:
        staff = _staff(request.login_account)
        grants = accesses_for_staff(staff) if staff else frozenset()
        all_access = bool(grants & {ACCESS_CURRICULUM, ACCESS_SUPER_ADMIN})
        if not all_access and ACCESS_COACH not in grants:
            return None, _response({'error': 'Access denied.', 'code': 'forbidden'}, 403)
        record = CoachCalendarEvent.objects.filter(event_key=key, event_type__in=tuple(FAMILIES)).first()
        allowed = bool(record) and (all_access or (
            _email(record.owner_email) == _email(staff.email)
            and bool(_email(staff.email))
            and any(str(row['id']) == str(record.learner_profile_id) for row in _learners(_email(staff.email)))))
        if not allowed:
            return None, _response({'error': 'Session not found.', 'code': 'not_found'}, 404)
        return record, None
    except DatabaseError:
        return None, _response({'error': 'Session could not be loaded.', 'code': 'session_unavailable'}, 503)


def _saved_session_evidence(request, record, job, *, part='all'):
    """Fresh authorization precedes cache access, including on downloads."""
    try:
        staff = _staff(request.login_account)
        grants = accesses_for_staff(staff) if staff else frozenset()
        if not grants & {ACCESS_CURRICULUM, ACCESS_SUPER_ADMIN, ACCESS_COACH}:
            return empty_evidence('unavailable')
        learner_ids = None
        if part != 'attendance' and not grants & {ACCESS_CURRICULUM, ACCESS_SUPER_ADMIN}:
            owner = _email(staff.email)
            profiles = LearnerProfile.objects.annotate(owner_key=Lower(Trim('coach_email')),
                enrolment_aptem=Subquery(EnrolmentUser.objects.filter(id=OuterRef('enrolment_id')).values('aptem_id')[:1])
                ).filter(owner_key=owner).values('aptem_id', 'enrolment_aptem')
            learner_ids = sorted({int(value) for row in profiles
                if (value := row['enrolment_aptem'] if row['enrolment_aptem'] not in (None, '') else row['aptem_id']) is not None
                and str(value).isdecimal() and int(value) > 0})
        return saved_evidence(record, job, learner_ids=learner_ids, part=part)
    except DatabaseError:
        return empty_evidence('unavailable')


def _with_saved_evidence(request, record, job, attendance, *, part='all'):
    if part == 'attendance' and attendance['state'] == 'available':
        return None, attendance
    evidence = _saved_session_evidence(request, record, job, part=part)
    if part != 'attendance':
        from coach_api.completion_status import completion_summary
        evidence = {**evidence, 'completion': completion_summary(record)}
    # A pending/failed fetch is not proof that the existing source has no report.
    # Preserve already verified local attendance; never infer missing invitees absent.
    if attendance['state'] != 'available' and evidence['attendance']['state'] == 'available':
        attendance = evidence['attendance']
    return {key: value for key, value in evidence.items() if key != 'attendance'}, attendance
