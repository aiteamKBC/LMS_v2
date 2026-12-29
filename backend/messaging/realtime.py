"""Instant delivery through AWS AppSync Events. The database stays the record.

Each sign-in has its own channel. A new message is published to the sign-ins of
the conversation's current members, so signing out, leaving a group or changing
coach stops delivery with the next message, even on a connection still open.

Clients renew their token every RENEW_SECONDS, which also marks the sign-in as
in use. One not seen for ACTIVE_SECONDS is not published to.

Off until MESSAGING_APPSYNC_HOST and MESSAGING_REALTIME_SECRET are both set.
"""
import base64
import hashlib
import hmac
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from functools import lru_cache

from django.conf import settings
from django.db import DatabaseError
from django.utils import timezone

from login.models import LoginSession

logger = logging.getLogger(__name__)

NAMESPACE = 'messaging'
TOKEN_SECONDS = 15 * 60
RENEW_SECONDS = 10 * 60
# login.sessions records activity at most every 5 minutes, so a client renewing
# on time can look up to 15 minutes idle.
ACTIVE_SECONDS = 20 * 60
TIMEOUT = (2, 3)
MAX_WAITING = 2000
HOST = re.compile(r'([a-z0-9]+)\.appsync-api\.([a-z0-9-]+)\.amazonaws\.com')

_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix='messaging-realtime')
_waiting = threading.BoundedSemaphore(MAX_WAITING)


def problem():
    """What is wrong with the configuration, or '' when it is complete or absent."""
    host, secret = settings.MESSAGING_APPSYNC_HOST, settings.MESSAGING_REALTIME_SECRET
    if not host and not secret:
        return ''
    if not HOST.fullmatch(host):
        return 'MESSAGING_APPSYNC_HOST must be the HTTP domain of an AppSync Event API.'
    if len(secret) < 32:
        return 'MESSAGING_REALTIME_SECRET must have at least 32 characters.'
    return ''


def enabled():
    return bool(settings.MESSAGING_APPSYNC_HOST and settings.MESSAGING_REALTIME_SECRET) and not problem()


def _sign(purpose, value):
    key = settings.MESSAGING_REALTIME_SECRET.encode()
    return hmac.new(key, f'{purpose}:{value}'.encode(), hashlib.sha256)


def channel_for(session_id):
    # AppSync allows letters, digits and dashes, up to 50 characters a segment.
    return f'{NAMESPACE}/{_sign("channel", session_id).hexdigest()[:40]}'


def token_for(channel, expires):
    """Checked by deploy/authorizer.py, which must read exactly this format."""
    claims = base64.urlsafe_b64encode(json.dumps({'channel': channel, 'exp': expires}).encode()).decode().rstrip('=')
    return f'{claims}.{_sign("token", claims).hexdigest()}'


def connection_details(session):
    if not enabled():
        return {'enabled': False}
    channel, expires = channel_for(session.pk), int(time.time()) + TOKEN_SECONDS
    host = settings.MESSAGING_APPSYNC_HOST
    return {
        'enabled': True,
        'url': f'wss://{host.replace(".appsync-api.", ".appsync-realtime-api.")}/event/realtime',
        'host': host, 'channel': f'/{channel}', 'token': token_for(channel, expires),
        'expiresAt': expires, 'renewAfterSeconds': RENEW_SECONDS,
    }


def announce(members, event_for):
    """Publish ``event_for(member)`` to each member's sign-ins. Call after the commit.

    The message is already saved: nothing here may fail or delay the response.
    """
    if not enabled():
        return
    members = {member.account_id: member for member in members}
    now = timezone.now()
    try:
        sessions = list(LoginSession.objects.filter(
            account_id__in=members, revoked_at__isnull=True, expires_at__gt=now,
            last_seen_at__gt=now - timedelta(seconds=ACTIVE_SECONDS)).values_list('pk', 'account_id'))
    except DatabaseError:
        logger.exception('Could not find who to deliver a message to.')
        return
    for session_id, account_id in sessions:
        if not _waiting.acquire(blocking=False):
            logger.error('Realtime delivery is backed up; clients will catch up from the API.')
            return
        try:
            _pool.submit(_deliver, channel_for(session_id), event_for(members[account_id]))
        except RuntimeError:  # the server is shutting down
            _waiting.release()
            return


def _deliver(channel, event):
    try:
        body = json.dumps({'channel': channel, 'events': [json.dumps(event)]})
        for attempt in range(2):  # clients ignore a message id they already have
            try:
                status = _post(body)
            except OSError:  # requests' network errors
                status = 0
            if status == 200:
                return
            if status and status < 500 and status != 429:
                break
        # No channel, token or text: a channel identifies somebody's sign-in.
        logger.warning('AppSync did not accept a message (status %s).', status)
    except Exception:
        logger.exception('Realtime delivery failed.')
    finally:
        _waiting.release()


@lru_cache(maxsize=1)
def _aws():
    # The server's own IAM role, as for other AWS services. No key to store.
    import boto3
    return boto3.Session()


def _post(body):
    import requests
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest

    host = settings.MESSAGING_APPSYNC_HOST
    signed = AWSRequest('POST', f'https://{host}/event', data=body.encode(),
                        headers={'Content-Type': 'application/json', 'Host': host})
    credentials = _aws().get_credentials()
    if credentials is None:
        raise RuntimeError('No AWS credentials for AppSync.')
    SigV4Auth(credentials.get_frozen_credentials(), 'appsync', HOST.fullmatch(host)[2]).add_auth(signed)
    return requests.post(signed.url, data=signed.body, headers=dict(signed.headers), timeout=TIMEOUT,
                         allow_redirects=False).status_code
