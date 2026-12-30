"""Encrypt and decrypt the short-lived calendar connection records with a key derived from
CREDENTIAL_ENCRYPTION_KEY.
"""
import base64
import hashlib
import json
import os

from cryptography.fernet import Fernet, InvalidToken

from curriculum_api.calendar_connection.domain.connection_rules import (
    ACCESS_TTL,
    CalendarConnectionError,
    STATE_TTL,
)
from curriculum_api.teams_imported_participants import text


def _cipher():
    raw = text(os.environ.get('CREDENTIAL_ENCRYPTION_KEY'))
    if not raw:
        raise CalendarConnectionError('Calendar connection encryption is not configured.', status=503)
    key = hashlib.sha256(('imported-teams-calendar-v1\0' + raw).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def _seal(value):
    return _cipher().encrypt(json.dumps(value, separators=(',', ':')).encode()).decode()


def _unseal(value):
    try:
        result = json.loads(_cipher().decrypt(value.encode(), ttl=ACCESS_TTL + STATE_TTL).decode())
        return result if isinstance(result, dict) else None
    except (InvalidToken, AttributeError, TypeError, ValueError):
        return None
