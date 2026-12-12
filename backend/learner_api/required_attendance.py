"""Explicit failure boundary for endpoints that require attendance in their DTO."""
import psycopg
from django.db import DatabaseError
from old_otjh.service import ServiceError


class RequiredAttendanceUnavailable(ServiceError):
    def __init__(self):
        super().__init__('Attendance is temporarily unavailable. Please try again.',
                         'attendance_unavailable', 503)


def read_required_attendance(read, *args, **kwargs):
    try:
        return read(*args, **kwargs)
    except (DatabaseError, psycopg.Error, TimeoutError) as error:
        raise RequiredAttendanceUnavailable() from error
    except RuntimeError as error:
        # This is the existing KBC reader's configuration failure. Do not
        # disguise unrelated programming errors as an unavailable dependency.
        if str(error) != 'KBC attendance database is not configured.':
            raise
        raise RequiredAttendanceUnavailable() from error
