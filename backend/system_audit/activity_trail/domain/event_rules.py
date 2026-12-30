"""Fixed values and pure cleaning of the activity trail: retention window, page sizes, event kinds, detail fields, text limits, client stamps, client IP and the requested workspace; no I/O.

Moved from system_audit/activity.py unchanged.
"""
import re
from datetime import datetime, timedelta, timezone

from curriculum_api.catalogue.domain import values as curriculum_values


#: Default Audit Trail read window. Stored activity history is retained in full.
RETENTION_DAYS = 7
DEFAULT_WINDOW_DAYS = RETENTION_DAYS
MAX_WINDOW_DAYS = RETENTION_DAYS
DEFAULT_PEOPLE_LIMIT = 200
#: One page of the people list. Smaller than the old cap on purpose: the cap was
#: how much could be reached at all, a page size is how much is read at once.
DEFAULT_PEOPLE_PAGE_SIZE = 50
MAX_PEOPLE_PAGE_SIZE = 200
#: ``?role=`` for the people who have no role recorded. A reserved word rather
#: than an empty value, because an empty one is indistinguishable from the
#: filter being absent and would read as "everybody".
NO_ROLE = '__none__'
MAX_EVENTS_PER_CALL = 60
MAX_PERSON_EVENTS = 2000
MAX_PERSON_CHANGES = 400
# How far back a browser-supplied stamp may sit before it is ignored. A queue
# that survived a sleeping laptop is worth keeping; a stamp from last week is a
# clock that cannot be trusted to order anything.
MAX_CLIENT_BACKDATE = timedelta(hours=12)
# What a browser may report. `page_view` is an arrival; the rest are the read
# actions taken while there. Writes are NOT in this list -- a save is recorded
# by the write helper itself, with a before and an after, and accepting a
# client's word for one would put an unverified edit in the audit trail.
EVENT_KINDS = {
    'page_view': 'Opened the page',
    'search': 'Searched',
    'filter': 'Changed a filter',
    'sort': 'Changed the order',
    'export': 'Exported',
    'download': 'Downloaded a file',
    'record_view': 'Opened a record',
    'tab': 'Switched tab',
    'print': 'Printed',
}
READ_ACTION_KINDS = tuple(kind for kind in EVENT_KINDS if kind != 'page_view')
# Free-text detail a browser may attach, and how much of it is kept. Anything
# else in `detail` is dropped: this column is descriptive context, never a place
# for page content, a payload or a token.
DETAIL_FIELDS = {
    'query': 120,
    'filter': 60,
    'value': 120,
    'tab': 60,
    'sort': 60,
    'format': 20,
    'fileName': 160,
    'count': 20,
    'scope': 60,
}
MAX_TEXT = 200
MAX_USER_AGENT = 256
_ID_PATTERN = re.compile(r'^[A-Za-z0-9@._:%+-]{1,120}$')


def clean(value, limit=MAX_TEXT):
    return curriculum_values.clean_str(value)[:limit]


def client_ip(request):
    forwarded = clean(request.META.get('HTTP_X_FORWARDED_FOR'), 200)
    if forwarded:
        return forwarded.split(',')[0].strip()[:60]
    return clean(request.META.get('REMOTE_ADDR'), 60)


def parse_client_stamp(value, now):
    """A browser stamp as naive UTC, or nothing.

    Never the future and never last week: a queue that survived a sleeping
    laptop is worth keeping, but a stamp from a badly set clock would reorder
    somebody's whole day, so it is refused and the server's own clock is used.
    """
    text = clean(value, 40)
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    if parsed > now + timedelta(minutes=5):
        return None
    if parsed < now - MAX_CLIENT_BACKDATE:
        return None
    return parsed


def clean_detail(value):
    """The allowlisted descriptive fields, and nothing else."""
    if not isinstance(value, dict):
        return {}
    detail = {}
    for key, limit in DETAIL_FIELDS.items():
        if key not in value:
            continue
        raw = value.get(key)
        if raw is None or isinstance(raw, (dict, list)):
            continue
        text = str(raw).strip()[:limit]
        if text:
            detail[key] = text
    return detail


def requested_workspace(request):
    """The ``?workspace=`` filter, or '' for every workspace.

    An unrecognised value is treated as no filter rather than as a workspace
    that matched nothing: an empty page is a claim that nobody did anything, and
    a typo must not be able to make that claim.
    """
    value = curriculum_values.clean_str(request.GET.get('workspace')).lower()
    if not value or value == 'all':
        return ''
    return value
