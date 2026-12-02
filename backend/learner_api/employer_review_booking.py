"""Employer booking of an existing, owned, employer-visible review only."""
import json
from datetime import date

from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.csrf import csrf_protect

from login.permissions import employer_or_staff
from .booking_calendar import booking_calendar_payload, booking_date_restriction
from .employer_portal import _owned_learner, _employer_progress_review_rows
from .views import _error


def bookable_review(event):
    status = event.get('status')
    if status not in {'not-scheduled', 'planned', 'scheduled'}:
        return False
    if event.get('source') not in {'progress-review', 'review'}:
        return False
    imported = event.get('importedReview')
    if imported and (imported.get('completedDate') or
                     imported.get('type', '').strip().lower() not in
                     {'progress review', 'progress review (+ skills radar)'}):
        return False
    # A source plan date is not a booking. A confirmed/reserved appointment
    # must be moved through the existing coach/learner reschedule workflow.
    if event.get('bookingReserved'):
        return False
    return not (event.get('scheduledDate') and event.get('scheduledTime')
                and (not imported or event.get('calendarEventKey'))
                and event.get('bookingStatus', status) in {'scheduled', 'in-progress'})


@csrf_protect
@employer_or_staff()
def employer_review_booking(request, employer_id, kind, learner_id, event_key):
    if request.method not in {'GET', 'POST'}:
        return _error('Method not allowed.', 405)
    learner, error = _owned_learner(employer_id, kind, learner_id)
    if error is not None:
        return error
    events, _, error = _employer_progress_review_rows(learner, event_key=event_key)
    if error is not None:
        return error
    if len(events) != 1:
        return _error('Review not found.', 404)
    event = events[0]
    if not bookable_review(event):
        return _error('This review cannot be booked. Refresh the meeting list or contact the coach.', 409)

    if request.method == 'GET':
        if 'date' in request.GET:
            from coach_api.booking_hours import validate_review_duration
            from .coach_availability import free_slots, uk_offset_minutes, AvailabilityUnavailable
            from .identity import learner_profile_for_source
            profile = learner_profile_for_source(learner, learner_id, active_only=True, heal=False)
            owner_email = (getattr(learner, 'coach_email', getattr(profile, 'coach_email', '')) or '').strip()
            if not profile or not owner_email:
                return _error('No coach has been assigned to this active learner.', 400)
            try:
                day = date.fromisoformat(request.GET['date'])
                duration = validate_review_duration(request.GET.get('durationMinutes', 60))
            except (ValueError, TypeError):
                return _error('Choose a valid date and duration.', 400)
            restriction = booking_date_restriction(day)
            if restriction:
                return _error(restriction.message, 400)
            try:
                times = free_slots(owner_email, day, uk_offset_minutes(day), duration=duration, review_hours=True)
            except AvailabilityUnavailable as exc:
                return _error(str(exc), 503)
            response = JsonResponse({'times': times})
        else:
            response = JsonResponse({'learner': {'kind': kind, 'id': learner_id},
                                     'events': [{**event, 'status': 'not-scheduled'}],
                                     'bookingCalendar': booking_calendar_payload(), 'csrfToken': get_token(request)})
    else:
        try:
            payload = json.loads(request.body or b'{}')
        except (ValueError, UnicodeDecodeError):
            return _error('Invalid JSON body.', 400)
        if not isinstance(payload, dict):
            return _error('A booking object is required.', 400)
        # The route and authorized source supply every identity. Client fields
        # cannot switch learner, coach, meeting type or review occurrence.
        allowed = {'scheduledDate', 'scheduledTime', 'durationMinutes', 'notes', 'timezoneOffsetMinutes'}
        if set(payload) - allowed:
            return _error('Only booking date, time, duration and notes may be supplied.', 400)
        if not isinstance(payload.get('scheduledDate'), str) or not isinstance(payload.get('scheduledTime'), str):
            return _error('Choose a valid booking date and time.', 400)
        review_id = event.get('reviewId') or (event.get('importedReview') or {}).get('id')
        canonical = {**payload, 'sessionType': event['source'], 'eventKey': event['eventKey']}
        if review_id:
            planned = event.get('targetDate') or event.get('date') or payload.get('scheduledDate', '')
            canonical.update(reviewId=review_id, assignmentMonth=event.get('assignmentMonth') or planned[:7])
        from .calendar import book_calendar_session
        # Keep the authenticated employer on the request for attribution. The
        # shared operation retains availability, reservation locks, idempotency,
        # source association and Graph failure handling used by learner booking.
        response = book_calendar_session(request, kind, learner_id, payload=canonical)
    response['Cache-Control'] = 'private, no-store'
    return response
