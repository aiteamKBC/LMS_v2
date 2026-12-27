"""Time-limited lecture links bound to an existing, active recipient.

Issuing a link neither sends mail nor creates attendance or feedback records.
The bearer is kept in the URL fragment, never in query strings or access logs.
"""
from datetime import timedelta
from functools import wraps

from django.core import signing
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from .helpers import json_body, json_error
from .models import FeedbackDeliveryRecipient
from .permissions import require_staff

PREFIX = 'personal.'
SALT = 'engagement.lecture_recipient_link.v1'
LINK_TTL = timedelta(days=30)
INVALID_LINK = 'This feedback link is unavailable or has expired. Please contact Quality Support.'


def is_personal_token(token):
    return isinstance(token, str) and token.startswith(PREFIX)


def _identity(recipient):
    value = f'{recipient.pk}:{recipient.delivery_id}:{recipient.learner_id}:{recipient.assigned_at.isoformat()}'
    return salted_hmac(SALT, value, algorithm='sha256').hexdigest()


def recipient_link_token(recipient):
    if recipient.revoked_at is not None:
        raise ValueError('The feedback recipient is no longer active.')
    return PREFIX + signing.dumps({'recipient': recipient.pk, 'identity': _identity(recipient)}, salt=SALT)


def recipient_for_token(token, *, lock=False):
    if not is_personal_token(token) or len(token) > 1024:
        return None
    try:
        payload = signing.loads(token[len(PREFIX):], salt=SALT, max_age=LINK_TTL)
    except (signing.BadSignature, ValueError, TypeError):
        return None
    if (not isinstance(payload, dict) or type(payload.get('recipient')) is not int
            or not isinstance(payload.get('identity'), str)):
        return None
    query = FeedbackDeliveryRecipient.objects
    if lock:
        # Lock only this table, independent of nullable related joins.
        query = query.select_for_update()
    recipient = query.filter(pk=payload['recipient'], revoked_at__isnull=True).first()
    if recipient is None or not constant_time_compare(_identity(recipient), payload['identity']):
        return None
    return recipient


def protect_personal_request(view):
    """Serialize bearer writes with recipient revocation, preserving the QR flow."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if request.method == 'GET':
            token = request.headers.get('X-Lecture-Feedback-Token')
        elif request.content_type == 'multipart/form-data':
            token = request.POST.get('token')
        else:
            payload = json_body(request) or {}
            token = payload.get('token') if isinstance(payload, dict) else None
        if not is_personal_token(token):
            return view(request, *args, **kwargs)
        with transaction.atomic():
            if recipient_for_token(token, lock=True) is None:
                response = json_error(INVALID_LINK, status=404)
            else:
                response = view(request, *args, **kwargs)
            response['Cache-Control'] = 'private, no-store'
            return response
    return wrapped


@require_staff
def issue_recipient_link(request, delivery_id, recipient_id):
    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)
    recipient = FeedbackDeliveryRecipient.objects.select_related('delivery__form').filter(
        pk=recipient_id, delivery_id=delivery_id, revoked_at__isnull=True,
    ).first()
    if recipient is None:
        return json_error('Lecture feedback recipient not found.', status=404)
    # Validate exactly the access that this bearer will grant before issuing it.
    from .lecture_public_feedback import _access
    token = recipient_link_token(recipient)
    _, _, error = _access(token, None)
    if error is not None:
        return json_error('Lecture feedback recipient not found.', status=404)
    response = JsonResponse({
        'path': '/lecture-feedback#token=' + token,
        'expiresAt': (timezone.now() + LINK_TTL).isoformat(),
    })
    response['Cache-Control'] = 'private, no-store'
    return response
