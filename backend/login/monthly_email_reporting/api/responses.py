"""JSON errors, the error guard of every endpoint, and CSV responses.

Moved from login/monthly_email_analytics.py unchanged.
"""
import csv
import io
import logging

from django.db import DatabaseError
from django.http import HttpResponse, JsonResponse
from login.monthly_email_reporting.domain.csv_rules import csv_safe
from login.monthly_email_reporting.domain.report_rules import BadRequest, EXPORT_MAX_ROWS

logger = logging.getLogger('login.monthly_email_analytics')


def _error(message, status, code=None):
    payload = {"error": message}
    if code:
        payload["code"] = code
    return JsonResponse(payload, status=status)


def _guarded(view):
    """Turn parameter and database failures into honest JSON errors."""
    def wrapped(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except BadRequest as exc:
            return _error(str(exc), 400, code="bad_request")
        except DatabaseError as exc:
            # Only the view, the exception class and the SQLSTATE code: a
            # driver message can quote parameter values (an email, a name), so
            # neither the message, the SQL, the parameters nor a traceback is
            # logged.
            cause = exc.__cause__ or exc
            logger.error(
                "monthly learner email analytics: %s could not read data (%s, sqlstate=%s)",
                view.__name__, type(cause).__name__, getattr(cause, "sqlstate", None) or "unknown",
            )
            return _error(
                "The monthly learner email data could not be read. No figures are shown rather than partial ones.",
                502,
                code="database_unavailable",
            )
    wrapped.__name__ = view.__name__
    wrapped.__doc__ = view.__doc__
    return wrapped


def _csv_response(filename, header, rows):
    buffer = io.StringIO()
    # BOM so Excel opens UTF-8 names correctly.
    buffer.write("﻿")
    writer = csv.writer(buffer)
    writer.writerow(header)
    for row in rows:
        writer.writerow([csv_safe(cell) for cell in row])
    response = HttpResponse(buffer.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _too_large(count):
    return _error(
        f"This export would contain {count} rows, above the {EXPORT_MAX_ROWS}-row limit. Narrow the filters and try again.",
        413,
        code="export_too_large",
    )
