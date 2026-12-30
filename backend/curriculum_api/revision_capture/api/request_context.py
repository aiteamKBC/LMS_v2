"""Middleware and request readers that put the signed-in account and the request's source on the thread.

Moved from curriculum_api/versioning.py unchanged.
"""
from urllib.parse import urlsplit

from curriculum_api.revision_capture.application.actor_context import (
    audit_context,
    discard_context,
    set_actor,
    set_source,
)
from curriculum_api.revision_capture.application.revision_recording import discard_pending
from curriculum_api.revision_capture.domain.capture_rules import ALLOWED_SOURCES
from curriculum_api.versioning import clean, safe_metadata


class ActorMiddleware:
    """Park the signed-in account where the write helpers can reach it.

    Must run after ``login.middleware.LoginSessionMiddleware``, which is what
    sets ``request.login_account``. The clear in ``finally`` is not optional:
    threads are reused between requests, and a leaked actor would attribute one
    person's save to whoever happened to be served before them.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Cleared on the way IN, not on the way out. Anything still buffered from
        # an earlier request on this thread belongs to a transaction that rolled
        # back -- a committed one flushed on commit -- so it is dropped rather
        # than written: a mutation that failed must not leave an audit record
        # saying it succeeded, and one request's buffer must never reach another.
        #
        # Doing it on the way out instead would throw away the buffer of a
        # request whose transaction commits after the middleware returns, which
        # is what happens under ATOMIC_REQUESTS and under the test runner.
        discard_pending()
        # The context is cleared with the buffer and for the same reason: a block
        # whose transaction rolled back may never have reached its `__exit__`,
        # and one request's "this is a recalculation" must not survive into the
        # next request served on this thread.
        discard_context()
        account = getattr(request, 'login_account', None)
        set_actor(account)
        set_source(request_source(request))
        try:
            with audit_context(metadata=request_metadata(request)):
                return self.get_response(request)
        finally:
            set_actor(None)
            discard_context()


def request_source(request):
    """What kind of write this is, from the request rather than from the body.

    The client may *say* a save is an auto-save -- that is metadata, and it is
    read here -- but it can only ever choose between labels for a write the
    backend has already authenticated and is about to perform itself. It cannot
    name the actor, the action or the values.
    """
    declared = clean(request.headers.get('X-Curriculum-Save-Source')).lower()[:32]
    if declared in ALLOWED_SOURCES:
        return declared
    return ''


def request_metadata(request):
    """Request location, never a request body or a URL's query credentials.

    The browser path is descriptive client context, not evidence of permission.
    The actor and the persisted changes still come exclusively from the server.
    """
    from system_audit import pages

    metadata = {'request_path': request.path, 'request_method': request.method}
    path = clean(request.headers.get('X-Audit-Page'))
    origin = 'browser'
    if not path:
        referer = clean(request.headers.get('Referer'))
        try:
            parsed = urlsplit(referer)
            if parsed.netloc == request.get_host():
                path = parsed.path
                origin = 'referer'
        except ValueError:
            pass
    if path.startswith('/') and not path.startswith('//') and '\\' not in path:
        path = pages.clean_path(path)
        if not pages.excluded(path) or path.startswith(('/learner/', '/old-otjh')):
            page = pages.resolve(path)
            metadata.update(page_path=path, page_label=page['pageLabel'],
                            page_workspace=page['workspace'], page_source=origin)
    return safe_metadata(metadata)
