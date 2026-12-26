"""Signed portal notifications are read hints, never writes to ticket status."""
import hashlib
import hmac
import os
import re
import time
from uuid import UUID

from django.db import connection, transaction
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from coach_api import graph_wakeup
from . import worker_clock


def _verified(request, key):
    stamp = request.headers.get('X-Quality-Time', '')
    signature = request.headers.get('X-Quality-Signature', '')
    if (request.content_type != 'application/octet-stream' or request.META.get('CONTENT_LENGTH') != '73'
            or not re.fullmatch('[0-9]{10}', stamp) or abs(int(time.time()) - int(stamp)) > 300
            or not re.fullmatch('[0-9a-f]{64}', signature)):
        return None
    body = request.read(74)
    signed = b'quality.v1.' + stamp.encode('ascii') + b'.' + body
    if not hmac.compare_digest(hmac.new(key.encode(), signed, hashlib.sha256).hexdigest(), signature):
        return None
    try:
        ticket, event = (UUID(value) for value in body.decode('ascii').split('.'))
    except ValueError:
        return None
    if body == f'{ticket}.{event}'.encode('ascii') and event.version == 4:
        return ticket, event
    return None


@csrf_exempt
@require_POST
def receive(request):
    from .quality_ticket_runtime import signal_worker
    key = os.environ.get('LMS_QUALITY_WEBHOOK_SECRET', '').strip()
    if len(key) < 32 or not graph_wakeup.enabled():
        return HttpResponse(status=503)
    verified = _verified(request, key)
    if not verified:
        return HttpResponse(status=403)
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("""INSERT INTO "Feedback".quality_hints(ticket_id,event_id) VALUES (%s,%s)
            ON CONFLICT DO NOTHING""", verified)
        if cursor.rowcount:
            worker_clock.expedite('portal')
            transaction.on_commit(signal_worker, robust=True)
    return HttpResponse(status=202)


def pending(limit):
    with connection.cursor() as cursor:
        cursor.execute("""SELECT event_id,ticket_id FROM "Feedback".quality_hints
            WHERE completed_at IS NULL ORDER BY received_at,event_id LIMIT %s""", [limit])
        return cursor.fetchall()


def complete(events):
    with connection.cursor() as cursor:
        cursor.execute("""UPDATE "Feedback".quality_hints SET completed_at=now()
            WHERE event_id=ANY(%s::uuid[]) AND completed_at IS NULL""", [list(events)])


def expire():
    # Retain replay protection well beyond the signature window, including clock skew.
    with connection.cursor() as cursor:
        cursor.execute("""DELETE FROM "Feedback".quality_hints WHERE completed_at<now()-interval '1 day'""")
