"""Event and event booking payloads; no I/O.

Moved from engagement_api/views.py unchanged.
"""

def event_to_dict(event, *, include_check_in=False):
    data = {
        'id': event.id,
        'title': event.title,
        'description': event.description,
        'date': event.date,
        'time': event.time,
        'eventDate': event.event_date.isoformat() if event.event_date else None,
        'startTime': event.start_time.strftime('%H:%M') if event.start_time else None,
        'endTime': event.end_time.strftime('%H:%M') if event.end_time else None,
        'location': event.location,
        'type': event.type,
        'attendees': event.attendees,
        'status': event.status,
        'organizer': event.organizer,
    }
    if include_check_in:
        data['checkInToken'] = str(event.check_in_token)
    return data


def event_booking_to_dict(booking):
    return {
        'id': booking.id,
        'eventId': booking.event_id,
        'learnerId': booking.enrolment_id,
        'learner': booking.learner_name,
        'email': booking.learner_email,
        'status': booking.status,
        'bookedAt': booking.booked_at.isoformat(),
        'cancelledAt': booking.cancelled_at.isoformat() if booking.cancelled_at else None,
    }
