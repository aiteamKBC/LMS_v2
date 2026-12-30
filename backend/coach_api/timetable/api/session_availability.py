"""Whether a student-support or catch-up session fits at a time: the 409/503 response when the coach's support slot or Outlook is not free, else None."""
from coach_api.calendar_booking.application.reservations import LearnerCalendarConflict

from django.http import JsonResponse


def coach_session_availability_error(kind, owner, day, start, duration, record=None):
    from coach_api.booking_availability import CoachAvailabilityUnavailable, ensure_coach_outlook_available, ensure_coach_support_slot_available
    from coach_api.booking_reservations import calendar_record_occupies_slot
    if kind not in {"student-support", "catch-up"}:
        return None
    if record and calendar_record_occupies_slot(record) and (
            record.scheduled_date, record.scheduled_time, record.duration_minutes) == (day, start, duration):
        return None
    check = ensure_coach_support_slot_available if kind == "student-support" else ensure_coach_outlook_available
    try:
        check(owner, day, start, duration, **({"record": record} if record else {}))
    except LearnerCalendarConflict as exc:
        return JsonResponse({"detail": str(exc)}, status=409)
    except CoachAvailabilityUnavailable as exc:
        return JsonResponse({"detail": str(exc)}, status=503)
    return None
