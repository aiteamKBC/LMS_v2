"""Club, meeting, meeting attendance and membership endpoints.

Moved from engagement_api/views.py unchanged; views re-exports every name.
"""
from django.http import JsonResponse
from engagement_api.attendance_marking.domain.attendance_values import attendance_to_dict
from engagement_api.attendance_marking.infrastructure.attendance_records import (
    _mark_attendance_records,
)
from engagement_api.clubs.domain.club_values import club_to_dict, meeting_to_dict, member_to_dict
from engagement_api.helpers import json_body, json_error, require_fields
from engagement_api.models import Club, ClubMeeting, ClubMeetingAttendance, ClubMembership
from engagement_api.permissions import actor_name, learner_read_scope, require_staff, staff_error


def clubs_collection(request):
    if request.method == 'GET':
        clubs = Club.objects.prefetch_related('meetings', 'memberships').all().order_by('name')
        # Learners see only the club(s) staff assigned them to (read-only —
        # there is no learner-facing join/leave); staff see every club.
        learner_id, error = learner_read_scope(request)
        if error:
            return error
        if learner_id:
            clubs = clubs.filter(memberships__enrolment_id=learner_id, memberships__status='active')
        return JsonResponse({'clubs': [club_to_dict(c) for c in clubs]})

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    error = staff_error(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    missing = require_fields(payload, ['name', 'location', 'ambassador', 'ambassadorRole'])
    if missing:
        return json_error('Missing required fields.', fields=missing)

    club = Club.objects.create(
        name=payload['name'],
        location=payload['location'],
        description=payload.get('description', ''),
        ambassador=payload['ambassador'],
        ambassador_role=payload['ambassadorRole'],
        members=payload.get('members', 0),
        sample_members=payload.get('sampleMembers', []),
        active=bool(payload.get('active', True)),
    )
    return JsonResponse({'created': True, 'club': club_to_dict(club)}, status=201)


def club_detail(request, pk):
    try:
        club = Club.objects.prefetch_related('meetings').get(pk=pk)
    except Club.DoesNotExist:
        return json_error('Club not found.', status=404)

    if request.method == 'GET':
        return JsonResponse({'club': club_to_dict(club)})

    if request.method == 'DELETE':
        error = staff_error(request)
        if error:
            return error
        # The FK from ClubMeeting is ON DELETE CASCADE, so the club's
        # meetings go with it.
        club.delete()
        return JsonResponse({'deleted': True})

    if request.method != 'PATCH':
        return json_error('Method not allowed.', status=405)

    error = staff_error(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    direct_fields = ['name', 'location', 'description', 'ambassador', 'members', 'active']
    for field in direct_fields:
        if field in payload:
            setattr(club, field, payload[field])
    if 'ambassadorRole' in payload:
        club.ambassador_role = payload['ambassadorRole']
    if 'sampleMembers' in payload:
        club.sample_members = payload['sampleMembers']

    club.save()
    return JsonResponse({'club': club_to_dict(club)})


@require_staff
def club_meetings_collection(request, club_id):
    try:
        club = Club.objects.get(pk=club_id)
    except Club.DoesNotExist:
        return json_error('Club not found.', status=404)

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    missing = require_fields(payload, ['title'])
    if missing:
        return json_error('Missing required fields.', fields=missing)

    meeting = ClubMeeting.objects.create(
        club=club,
        title=payload['title'],
        scheduled=bool(payload.get('scheduled', False)),
        date=payload.get('date'),
        time=payload.get('time'),
        venue=payload.get('venue'),
        attendees=payload.get('attendees', 0),
    )
    return JsonResponse({'created': True, 'meeting': meeting_to_dict(meeting)}, status=201)


@require_staff
def club_meeting_detail(request, club_id, pk):
    try:
        meeting = ClubMeeting.objects.get(pk=pk, club_id=club_id)
    except ClubMeeting.DoesNotExist:
        return json_error('Meeting not found.', status=404)

    if request.method == 'DELETE':
        meeting.delete()
        return JsonResponse({'deleted': True})

    if request.method != 'PATCH':
        return json_error('Method not allowed.', status=405)

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    direct_fields = ['title', 'date', 'time', 'venue', 'attendees']
    for field in direct_fields:
        if field in payload:
            setattr(meeting, field, payload[field])
    if 'scheduled' in payload:
        meeting.scheduled = bool(payload['scheduled'])

    meeting.save()
    return JsonResponse({'meeting': meeting_to_dict(meeting)})


@require_staff
def club_meeting_attendance_collection(request, club_id, meeting_id):
    try:
        meeting = ClubMeeting.objects.get(pk=meeting_id, club_id=club_id)
    except ClubMeeting.DoesNotExist:
        return json_error('Meeting not found.', status=404)

    if request.method == 'GET':
        members = ClubMembership.objects.filter(club_id=club_id, status='active').order_by('learner_name')
        marks = {a.enrolment_id: a for a in meeting.attendance.all()}
        roster = [
            {
                'learnerId': member.enrolment_id,
                'learnerName': member.learner_name,
                'status': marks[member.enrolment_id].status if member.enrolment_id in marks else None,
                'markedBy': marks[member.enrolment_id].marked_by if member.enrolment_id in marks else None,
                'markedAt': marks[member.enrolment_id].marked_at.isoformat() if member.enrolment_id in marks else None,
            }
            for member in members
        ]
        return JsonResponse({'roster': roster})

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    def save_mark(learner_id, learner_name, status, marker):
        attendance, _ = ClubMeetingAttendance.objects.update_or_create(
            meeting=meeting, enrolment_id=learner_id,
            defaults={'learner_name': learner_name, 'status': status, 'marked_by': marker},
        )
        return attendance

    saved, error = _mark_attendance_records(
        request, payload, save_mark=save_mark,
        rule_key='club_meeting_attended',
        event_reference=lambda lid: f'club_meeting:{meeting.id}:learner:{lid}',
        reason=f'Attended "{meeting.title}"',
    )
    if error:
        return error

    present_count = meeting.attendance.filter(status='present').count()
    ClubMeeting.objects.filter(pk=meeting.pk).update(attendees=present_count)
    meeting.refresh_from_db()
    return JsonResponse({'meeting': meeting_to_dict(meeting), 'roster': [attendance_to_dict(a) for a in saved]})


@require_staff
def club_members_collection(request, club_id):
    """Staff-assigned club membership — learners never join themselves."""
    try:
        club = Club.objects.get(pk=club_id)
    except Club.DoesNotExist:
        return json_error('Club not found.', status=404)

    if request.method == 'GET':
        members = club.memberships.filter(status='active').order_by('learner_name')
        return JsonResponse({'members': [member_to_dict(m) for m in members]})

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    missing = require_fields(payload, ['learnerId', 'learnerName'])
    if missing:
        return json_error('Missing required fields.', fields=missing)

    learner_id = str(payload['learnerId'])
    existing = ClubMembership.objects.filter(club=club, enrolment_id=learner_id, status='active').first()
    if existing:
        return JsonResponse({'created': False, 'member': member_to_dict(existing)})

    member = ClubMembership.objects.create(
        club=club,
        enrolment_id=learner_id,
        learner_name=payload['learnerName'],
        assigned_by=actor_name(request),
    )
    return JsonResponse({'created': True, 'member': member_to_dict(member)}, status=201)


@require_staff
def club_member_detail(request, club_id, learner_id):
    if request.method != 'DELETE':
        return json_error('Method not allowed.', status=405)

    updated = ClubMembership.objects.filter(
        club_id=club_id, enrolment_id=str(learner_id), status='active',
    ).update(status='removed')
    if not updated:
        return json_error('Membership not found.', status=404)
    return JsonResponse({'removed': True})
