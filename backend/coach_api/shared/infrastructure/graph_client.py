"""Microsoft Graph credentials, token cache and HTTP transport for coach code."""

from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.connections import load_env_file
from coach_api.shared.infrastructure.graph_settings import MICROSOFT_GRAPH_DEFAULT_BASE_URL
from coach_api.shared.infrastructure.graph_settings import MICROSOFT_GRAPH_DEFAULT_SCOPE
from coach_api.shared.infrastructure.graph_settings import MICROSOFT_GRAPH_DEFAULT_TIMEZONE
from config.observability import metric_event
from config.performance import stage as performance_stage
from config.retry import retry_call
from time import monotonic
from time import perf_counter
from time import sleep as _sleep
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request
import hashlib
import json
import os
import threading


def get_graph_settings() -> dict[str, str]:
    """Credentials for the app-only Graph client (Teams meetings, calendar sync).

    MICROSOFT_GRAPH_* comes first and deliberately so. The bare MICROSOFT_CLIENT_ID
    name is shared with the learner calendar-connection OAuth app, which is a
    delegated-auth registration holding no application roles; whichever of the two
    the .env declares last used to win here, so adding that app silently repointed
    Teams booking at credentials Graph answers with 403 ErrorAccessDenied. The old
    names stay as a fallback for deployments not yet carrying the dedicated ones.
    """
    load_env_file()
    return {
        "tenant_id": clean_text(
            os.environ.get("MICROSOFT_GRAPH_TENANT_ID")
            or os.environ.get("MICROSOFT_TENANT_ID")
            or os.environ.get("TENANTID")
        ),
        "client_id": clean_text(
            os.environ.get("MICROSOFT_GRAPH_CLIENT_ID")
            or os.environ.get("MICROSOFT_CLIENT_ID")
            or os.environ.get("CLIENTID")
        ),
        "client_secret": clean_text(
            os.environ.get("MICROSOFT_GRAPH_CLIENT_SECRET")
            or os.environ.get("MICROSOFT_CLIENT_SECRET")
        ),
        "scope": clean_text(os.environ.get("MICROSOFT_GRAPH_SCOPE")) or MICROSOFT_GRAPH_DEFAULT_SCOPE,
        "base_url": clean_text(os.environ.get("MICROSOFT_GRAPH_BASE_URL")) or MICROSOFT_GRAPH_DEFAULT_BASE_URL,
        "timezone": clean_text(os.environ.get("MICROSOFT_GRAPH_TIMEZONE")) or MICROSOFT_GRAPH_DEFAULT_TIMEZONE,
    }


def has_graph_credentials() -> bool:
    settings = get_graph_settings()
    return all(settings[key] for key in ("tenant_id", "client_id", "client_secret", "scope", "base_url"))


# App-only Graph token, cached until shortly before it expires. Fetching one per
# call doubled every Graph round trip: a single Teams calendar create makes
# fifteen or more calls, and each one first paid a full trip to the token
# endpoint. Keyed on the credentials, so a rotated secret is never served a
# token issued for the old one. Locked because requests share worker threads.
_GRAPH_TOKEN_LOCK = threading.Lock()


_GRAPH_TOKEN_CACHE: dict = {"key": None, "value": None, "expires_at": 0.0}


#: Refresh this many seconds before the token actually expires.
_GRAPH_TOKEN_SKEW = 120


def forget_microsoft_graph_token() -> None:
    """Drop the cached token, so the next call asks Microsoft for a fresh one."""
    with _GRAPH_TOKEN_LOCK:
        _GRAPH_TOKEN_CACHE.update(key=None, value=None, expires_at=0.0)


def microsoft_graph_token() -> str:
    settings = get_graph_settings()
    if not has_graph_credentials():
        raise RuntimeError("Microsoft Graph credentials are not configured.")

    cache_key = hashlib.sha256(
        "\n".join(settings[name] for name in ("tenant_id", "client_id", "client_secret", "scope")).encode("utf-8")
    ).hexdigest()
    with _GRAPH_TOKEN_LOCK:
        if (_GRAPH_TOKEN_CACHE["key"] == cache_key and _GRAPH_TOKEN_CACHE["value"]
                and _GRAPH_TOKEN_CACHE["expires_at"] > monotonic()):
            return _GRAPH_TOKEN_CACHE["value"]
        return _fetch_microsoft_graph_token(settings, cache_key)


def _fetch_microsoft_graph_token(settings: dict, cache_key: str) -> str:
    token_url = f"https://login.microsoftonline.com/{settings['tenant_id']}/oauth2/v2.0/token"
    payload = urllib_parse.urlencode(
        {
            "client_id": settings["client_id"],
            "client_secret": settings["client_secret"],
            "scope": settings["scope"],
            "grant_type": "client_credentials",
        }
    ).encode("utf-8")
    request = urllib_request.Request(
        token_url,
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    # Transient DNS/network blips and Microsoft 429/5xx otherwise fail a booking
    # outright and leave the learner holding a slot nobody was told about, so
    # the token request is retried under the shared rule (config/retry.py:
    # 3 tries, backoff with jitter). Other HTTP errors are real rejections --
    # never retried. Asking for a token twice is harmless.
    def _request_token():
        with urllib_request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))

    try:
        data = retry_call(_request_token, base_delay=1.0, sleep=_sleep, name="Microsoft token request")
    except urllib_error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Microsoft token request failed: {exc.code} {detail}") from exc
    except urllib_error.URLError as exc:
        raise RuntimeError(f"Microsoft token request failed: {exc}") from exc

    access_token = data.get("access_token")
    if not access_token:
        raise RuntimeError("Microsoft token response did not include access_token.")
    try:
        lifetime = int(data.get("expires_in", 3600))
    except (TypeError, ValueError):
        lifetime = 3600
    _GRAPH_TOKEN_CACHE.update(
        key=cache_key, value=access_token,
        expires_at=monotonic() + max(lifetime - _GRAPH_TOKEN_SKEW, 60),
    )
    return access_token


@performance_stage('graph_http')
def microsoft_graph_request(
    method: str, path: str, *, payload: dict | None = None,
    extra_headers: dict | None = None,
) -> dict:
    """Call Microsoft Graph as the application.

    ``extra_headers`` carries request-scoped Graph preferences, notably
    ``Prefer: outlook.send-invitations="none"`` -- without it Graph emails every
    attendee on each write to a meeting, which turns a routine per-instance
    reconciliation into one message per instance per person.
    """
    from coach_api.graph_transport import GraphRequestError, html_error_details, read_graph_response, retry_after_seconds
    from curriculum_api.teams_original_calendar import current_calendar
    original = current_calendar()
    if original and original.path(path) is not None:
        return original.request(method, path, payload=payload, headers=extra_headers)
    if original:
        original.check_application_request(method, path)
    from coach_api import graph_delivery
    graph_delivery.check_provider()
    started = perf_counter()
    settings = get_graph_settings()
    from coach_api.graph_read_budget import remaining_graph_read_budget
    if remaining_graph_read_budget() == 0:
        raise TimeoutError('Microsoft Graph read budget exhausted.')
    try:
        token = microsoft_graph_token()
    except Exception:
        graph_delivery.provider_response(0)
        metric_event(
            "graph_call",
            **graph_delivery.call_dimensions(path),
            method=method.upper(),
            graph_status="token_error",
            latency_ms=round((perf_counter() - started) * 1000, 1),
        )
        raise
    url = f"{settings['base_url'].rstrip('/')}/{path.lstrip('/')}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    for header_name, header_value in (extra_headers or {}).items():
        name = clean_text(header_name)
        # Never let a caller override authentication.
        if name and name.lower() not in {"authorization"}:
            headers[name] = str(header_value)
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")

    request = urllib_request.Request(url, data=body, headers=headers, method=method.upper())
    try:
        remaining = remaining_graph_read_budget()
        if remaining is not None and remaining <= 0:
            raise TimeoutError('Microsoft Graph read budget exhausted.')
        raw = read_graph_response(request, opener=urllib_request.urlopen,
                                  **({'timeout': min(25, remaining), 'max_elapsed': remaining}
                                     if remaining is not None else {})).decode("utf-8")
    except urllib_error.HTTPError as exc:
        graph_delivery.provider_response(exc.code, retry_after_seconds(exc.headers))
        metric_event(
            "graph_call",
            **graph_delivery.call_dimensions(path),
            method=method.upper(),
            graph_status=f"http_{exc.code}",
            latency_ms=round((perf_counter() - started) * 1000, 1),
        )
        if exc.code == 401:
            # A revoked or expired token must not stay cached for the next call.
            # This call is not retried: it is reported exactly as before.
            forget_microsoft_graph_token()
        detail = exc.read().decode("utf-8", errors="ignore")
        graph_code = ""
        graph_message = ""
        request_id = ""
        try:
            parsed_detail = json.loads(detail) if detail else {}
            graph_error = parsed_detail.get("error") if isinstance(parsed_detail, dict) else {}
            if isinstance(graph_error, dict):
                graph_code = str(graph_error.get("code") or "").strip()
                graph_message = str(graph_error.get("message") or "").strip()
                inner_error = graph_error.get("innerError") or graph_error.get("innererror") or {}
                if isinstance(inner_error, dict):
                    request_id = str(
                        inner_error.get("request-id")
                        or inner_error.get("requestId")
                        or ""
                    ).strip()
        except (TypeError, ValueError, json.JSONDecodeError):
            graph_code, graph_message = html_error_details(detail, exc.code)
        if not request_id and exc.headers:
            request_id = str(
                exc.headers.get("request-id")
                or exc.headers.get("client-request-id")
                or ""
            ).strip()
        graph_delivery.record_failure(path, exc.code, graph_code)
        diagnostics = [f"HTTP {exc.code}"]
        if graph_code:
            diagnostics.append(f"code={graph_code}")
        if graph_message:
            diagnostics.append(f"message={graph_message}")
        if request_id:
            diagnostics.append(f"request-id={request_id}")
        raise GraphRequestError(
            f"Microsoft Graph {method.upper()} {path} failed: {'; '.join(diagnostics)}",
            status=exc.code, retry_after=retry_after_seconds(exc.headers), request_id=request_id,
            uncertain=getattr(exc, 'graph_write_uncertain', method.upper() not in ('GET', 'HEAD') and exc.code >= 500),
        ) from exc
    except (urllib_error.URLError, TimeoutError) as exc:
        graph_delivery.provider_response(0)
        metric_event(
            "graph_call",
            **graph_delivery.call_dimensions(path),
            method=method.upper(),
            graph_status="network_error",
            latency_ms=round((perf_counter() - started) * 1000, 1),
        )
        raise GraphRequestError(f"Microsoft Graph {method.upper()} {path} failed: Microsoft could not be reached.",
                                uncertain=method.upper() not in ('GET', 'HEAD')) from exc

    graph_delivery.provider_response(200)
    metric_event(
        "graph_call",
        **graph_delivery.call_dimensions(path),
        method=method.upper(),
        graph_status="success",
        latency_ms=round((perf_counter() - started) * 1000, 1),
    )
    return json.loads(raw) if raw else {}
