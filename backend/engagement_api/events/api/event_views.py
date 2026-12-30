"""Event, booking and event attendance endpoints.

Moved from engagement_api/views.py unchanged; views re-exports every name.
"""
from datetime import datetime, timezone

from django.db import transaction
from django.db.models import F
from django.http import JsonResponse
from django.utils.dateparse import parse_date, parse_time
from engagement_api.attendance_marking.domain.attendance_values import attendance_to_dict
from engagement_api.attendance_marking.infrastructure.attendance_records import (
    _mark_attendance_records,
)
from engagement_api.events.domain.event_values import event_booking_to_dict, event_to_dict
from engagement_api.helpers import json_body, json_error, require_fields
from engagement_api.models import Event, EventAttendance, EventBooking
from engagement_api.permissions import (
    is_staff,
    learner_read_scope,
    require_learner_identity,
    require_self_or_staff,
    require_staff,
    staff_error,
)


def events_collection(request):
    if request.method == 'GET':
        events = Event.objects.all().order_by('-created_at')
        include_check_in = is_staff(request)
        return JsonResponse({'events': [event_to_dict(e, include_check_in=include_check_in) for e in events]})

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    error = staff_error(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    missing = require_fields(payload, [
        'title', 'description', 'eventDate', 'startTime', 'endTime',
        'location', 'type', 'organizer',
    ])
    if missing:
        return json_error('Missing required fields.', fields=missing)

    if payload['type'] not in dict(Event.TYPE_CHOICES):
        return json_error('Invalid type.', status=400)

    event_date = parse_date(str(payload['eventDate']))
    start_time = parse_time(str(payload['startTime']))
    end_time = parse_time(str(payload['endTime']))
    if not event_date or not start_time or not end_time or start_time >= end_time:
        return json_error('Choose a valid event date and an end time after the start time.')

    event = Event.objects.create(
        title=payload['title'],
        description=payload['description'],
        date=event_date.strftime('%d %b %Y').lstrip('0'),
        time=f'{start_time.strftime("%H:%M")} - {end_time.strftime("%H:%M")}',
        event_date=event_date,
        start_time=start_time,
        end_time=end_time,
        location=payload['location'],
        type=payload['type'],
        attendees=payload.get('attendees', 0),
        status=payload.get('status', 'upcoming'),
        organizer=payload['organizer'],
    )
    return JsonResponse({'created': True, 'event': event_to_dict(event, include_check_in=True)}, status=201)


def event_detail(request, pk):
    try:
        event = Event.objects.get(pk=pk)
    except Event.DoesNotExist:
        return json_error('Event not found.', status=404)

    if request.method == 'GET':
        return JsonResponse({'event': event_to_dict(event, include_check_in=is_staff(request))})

    if request.method == 'DELETE':
        error = staff_error(request)
        if error:
            return error
        event.delete()
        return JsonResponse({'deleted': True})

    if request.method != 'PATCH':
        return json_error('Method not allowed.', status=405)

    error = staff_error(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    if 'type' in payload and payload['type'] not in dict(Event.TYPE_CHOICES):
        return json_error('Invalid type.', status=400)
    if 'status' in payload and payload['status'] not in dict(Event.STATUS_CHOICES):
        return json_error('Invalid status.', status=400)

    structured = {}
    if any(field in payload for field in ('eventDate', 'startTime', 'endTime')):
        event_date = parse_date(str(payload.get('eventDate') or event.event_date or ''))
        start_time = parse_time(str(payload.get('startTime') or event.start_time or ''))
        end_time = parse_time(str(payload.get('endTime') or event.end_time or ''))
        if not event_date or not start_time or not end_time or start_time >= end_time:
            return json_error('Choose a valid event date and an end time after the start time.')
        structured = {
            'event_date': event_date,
            'start_time': start_time,
            'end_time': end_time,
            'date': event_date.strftime('%d %b %Y').lstrip('0'),
            'time': f'{start_time.strftime("%H:%M")} - {end_time.strftime("%H:%M")}',
        }

    direct_fields = [
        'title', 'description', 'location', 'type',
        'attendees', 'status', 'organizer',
    ]
    for field in direct_fields:
        if field in payload:
            setattr(event, field, payload[field])

    for field, value in structured.items():
        setattr(event, field, value)

    event.save()
    return JsonResponse({'event': event_to_dict(event, include_check_in=True)})


def event_bookings_collection(request):
    if request.method == 'GET':
        learner_id, error = learner_read_scope(request)
        if error:
            return error
        bookings = EventBooking.objects.select_related('event').order_by('-booked_at')
        if learner_id:
            bookings = bookings.filter(enrolment_id=learner_id)
        return JsonResponse({'bookings': [event_booking_to_dict(booking) for booking in bookings]})

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    learner_id, learner_name, error = require_learner_identity(request)
    if error:
        return error

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')
    missing = require_fields(payload, ['eventId'])
    if missing:
        return json_error('Missing required fields.', fields=missing)

    with transaction.atomic():
        try:
            event = Event.objects.select_for_update().get(pk=payload['eventId'])
        except Event.DoesNotExist:
            return json_error('Event not found.', status=404)
        if event.status == 'completed':
            return json_error('Completed events cannot be booked.', status=400)

        booking, created = EventBooking.objects.select_for_update().get_or_create(
            event=event,
            enrolment_id=learner_id,
            defaults={
                'learner_name': learner_name,
                'learner_email': payload.get('learnerEmail', ''),
            },
        )
        if not created and booking.status == 'booked':
            return json_error('You have already booked this event.', status=409)
        if not created:
            booking.status = 'booked'
            booking.learner_name = learner_name
            booking.learner_email = payload.get('learnerEmail', booking.learner_email)
            booking.booked_at = datetime.now(timezone.utc)
            booking.cancelled_at = None
            booking.save()
        Event.objects.filter(pk=event.pk).update(attendees=F('attendees') + 1)
        event.refresh_from_db()

    return JsonResponse({'created': created, 'booking': event_booking_to_dict(booking), 'event': event_to_dict(event)}, status=201)


def event_booking_detail(request, pk):
    if request.method != 'DELETE':
        return json_error('Method not allowed.', status=405)

    with transaction.atomic():
        try:
            booking = EventBooking.objects.select_for_update().get(pk=pk)
        except EventBooking.DoesNotExist:
            return json_error('Event booking not found.', status=404)
        error = require_self_or_staff(request, booking.enrolment_id)
        if error:
            return error
        if booking.status == 'cancelled':
            return json_error('This booking is already cancelled.', status=409)
        booking.status = 'cancelled'
        booking.cancelled_at = datetime.now(timezone.utc)
        booking.save(update_fields=['status', 'cancelled_at'])
        Event.objects.filter(pk=booking.event_id, attendees__gt=0).update(attendees=F('attendees') - 1)
        event = Event.objects.get(pk=booking.event_id)

    return JsonResponse({'cancelled': True, 'booking': event_booking_to_dict(booking), 'event': event_to_dict(event)})


@require_staff
def event_attendance_collection(request, event_id):
    try:
        event = Event.objects.get(pk=event_id)
    except Event.DoesNotExist:
        return json_error('Event not found.', status=404)

    if request.method == 'GET':
        bookings = EventBooking.objects.filter(event=event, status='booked').order_by('learner_name')
        marks = {a.enrolment_id: a for a in event.attendance.all()}
        roster = []
        seen_ids = set()
        for booking in bookings:
            seen_ids.add(booking.enrolment_id)
            mark = marks.get(booking.enrolment_id)
            roster.append({
                'learnerId': booking.enrolment_id,
                'learnerName': booking.learner_name,
                'email': mark.attendee_email if mark and mark.attendee_email else booking.learner_email,
                'attendeeType': mark.attendee_type if mark else 'learner',
                'attendanceSource': mark.attendance_source if mark else 'booking',
                'status': mark.status if mark else None,
                'markedBy': mark.marked_by if mark else None,
                'markedAt': mark.marked_at.isoformat() if mark else None,
                'booked': True,
            })
        # Walk-ins: attendance already recorded for a learner who wasn't (or
        # is no longer) booked.
        for learner_id, mark in marks.items():
            if learner_id in seen_ids:
                continue
            roster.append({
                'learnerId': mark.enrolment_id,
                'learnerName': mark.learner_name,
                'email': mark.attendee_email,
                'attendeeType': mark.attendee_type,
                'attendanceSource': mark.attendance_source,
                'status': mark.status,
                'markedBy': mark.marked_by,
                'markedAt': mark.marked_at.isoformat(),
                'booked': False,
            })
        return JsonResponse({'roster': roster})

    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)

    payload = json_body(request)
    if payload is None:
        return json_error('Invalid JSON body.')

    def save_mark(learner_id, learner_name, status, marker):
        attendance, _ = EventAttendance.objects.update_or_create(
            event=event, enrolment_id=learner_id,
            defaults={'learner_name': learner_name, 'status': status, 'marked_by': marker},
        )
        return attendance

    saved, error = _mark_attendance_records(
        request, payload, save_mark=save_mark,
        rule_key='event_attended',
        event_reference=lambda lid: f'event:{event.id}:learner:{lid}',
        reason=f'Attended "{event.title}"',
        can_award=lambda learner_id: not learner_id.startswith('guest:'),
    )
    if error:
        return error

    return JsonResponse({'roster': [attendance_to_dict(a) for a in saved]})
