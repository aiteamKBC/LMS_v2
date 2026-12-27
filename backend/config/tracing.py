"""Request tracing helpers (OpenTelemetry -> AWS X-Ray).

Tracing is switched on per ECS service by OTEL_ENABLED=true: then
docker-entrypoint.sh starts the web server under ``opentelemetry-instrument``,
which traces Django, psycopg, Valkey (redis), requests, httpx and boto calls
and sends every span to the ADOT collector next to the app in the same task.
The collector keeps errors, requests slower than 2 s and a 5% sample, and
sends them to X-Ray (infrastructure tracing.tf).

This module only adds two small things, and does nothing when tracing is off:

- ``annotate_request``: tags the request's span with the API it belongs to
  (``lms.api`` = learner, login, coach, ...), because day-api and night-api
  serve several APIs and X-Ray should still filter by API;
- ``current_trace_id``: the X-Ray trace ID of the current request, added to
  the JSON log lines, so a slow log line leads straight to its trace.
"""

from __future__ import annotations

try:  # the packages are in requirements.txt; optional for odd local setups
    from opentelemetry import trace as _trace
except ImportError:  # pragma: no cover
    _trace = None

API_ATTRIBUTE = 'lms.api'


def api_from_path(path: str) -> str:
    """'/learner_api/courses/' -> 'learner'; anything else -> 'other'."""
    first = (path or '').lstrip('/').split('/', 1)[0]
    if first.endswith('_api') and len(first) > 4:
        return first[:-4]
    if first == 'api':
        return 'shared'
    return 'other'


def _recording_span():
    if _trace is None:
        return None
    try:
        span = _trace.get_current_span()
        return span if span.is_recording() else None
    except Exception:  # tracing must never break a request or a log line
        return None


def annotate_request(path: str) -> None:
    span = _recording_span()
    if span is not None:
        try:
            span.set_attribute(API_ATTRIBUTE, api_from_path(path))
        except Exception:
            pass


def xray_trace_id(trace_id: int) -> str:
    """OpenTelemetry's 128-bit trace ID in X-Ray's '1-8hex-24hex' form."""
    if not trace_id:
        return ''
    hex_id = f'{trace_id:032x}'
    return f'1-{hex_id[:8]}-{hex_id[8:]}'


def current_trace_id() -> str:
    """The X-Ray trace ID of the current span, or '' when not traced."""
    if _trace is None:
        return ''
    try:
        context = _trace.get_current_span().get_span_context()
    except Exception:  # never let tracing break a log line
        return ''
    if not context.is_valid or not context.trace_flags.sampled:
        return ''
    return xray_trace_id(context.trace_id)
