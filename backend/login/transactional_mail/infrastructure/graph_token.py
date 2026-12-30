"""Graph endpoints and the cached client-credentials token.

Moved from login/email_azure.py unchanged.
"""
import hashlib
import httpx
import os
import threading
import time

from login.transactional_mail.domain.mail_errors import EmailNotConfigured, EmailSendError
from login.transactional_mail.infrastructure.mail_settings import is_configured, mail_config


GRAPH_BASE = os.environ.get("MICROSOFT_GRAPH_BASE_URL", "https://graph.microsoft.com/v1.0")
_TOKEN_ENDPOINT = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
_SCOPE = "https://graph.microsoft.com/.default"
_HTTP_TIMEOUT = 15.0
# Cached app-only token. Tokens last ~1 hour; re-fetching per email would add a
# round-trip and risk throttling. Guarded by a lock because Daphne serves
# requests from several threads.
_token_lock = threading.Lock()
_token_cache = {"value": None, "expires_at": 0.0}
_application_token_caches = {}
#: Refresh this many seconds before actual expiry.
_TOKEN_SKEW = 120


def _access_token(force_refresh=False, *, configuration=None):
    """Client-credentials token for Graph, cached until shortly before expiry."""
    cfg = mail_config() if configuration is None else configuration
    if not (is_configured() if configuration is None else is_configured(configuration)):
        raise EmailNotConfigured("Azure mail is not configured.")

    with _token_lock:
        cache = _token_cache
        if configuration is not None:
            # A dedicated sender must never reuse another app's bearer token.
            # Hash the credentials so no plaintext secret is retained in keys.
            identity = '\0'.join(str(cfg[key]) for key in ('tenant_id', 'client_id', 'client_secret'))
            key = hashlib.sha256(identity.encode()).hexdigest()
            cache = _application_token_caches.setdefault(key, {"value": None, "expires_at": 0.0})
        now = time.time()
        if not force_refresh and cache["value"] and cache["expires_at"] > now:
            return cache["value"]

        response = httpx.post(
            _TOKEN_ENDPOINT.format(tenant=cfg["tenant_id"]),
            data={
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "scope": _SCOPE,
                "grant_type": "client_credentials",
            },
            timeout=_HTTP_TIMEOUT,
        )
        if response.status_code != 200:
            # The body carries AADSTS codes that make misconfiguration
            # diagnosable (wrong secret, wrong tenant, consent not granted).
            raise EmailSendError(
                f"Azure token request failed ({response.status_code}): {response.text[:400]}"
            )

        payload = response.json()
        token = payload.get("access_token")
        if not token:
            raise EmailSendError("Azure token response contained no access_token.")

        cache["value"] = token
        cache["expires_at"] = now + max(
            int(payload.get("expires_in", 3600)) - _TOKEN_SKEW, 60
        )
        return token
