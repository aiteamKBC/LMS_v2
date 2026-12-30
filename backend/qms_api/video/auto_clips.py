"""Local New Era completion monitor. No session renewal or persistent media writes."""
from collections import OrderedDict
import logging
import threading
import time
from types import SimpleNamespace

from django.db import connections
from django.utils.timezone import now
from login.models import LoginSession
from login.local_preview import local_store
from login.permissions import _accesses_of

from . import reports
from .core import Blocked, digest, require

logger = logging.getLogger(__name__)
POLL_SECONDS = 120
MAX_BYTES = 128 * 1024**2
_sessions = set()
_guard = threading.Lock()
_locks = [threading.Lock() for _ in range(32)]
_clips = OrderedDict()


def prepared(session_id, version, encode):
    """Share an in-flight cut with playback only after both have checked access."""
    key = (session_id, version)
    with _locks[int(version[:2], 16) % len(_locks)]:
        with _guard:
            if key in _clips:
                _clips.move_to_end(key)
                return _clips[key]
        data = encode()
        with _guard:
            if session_id in _sessions:
                _clips[key] = data
                while sum(map(len, _clips.values())) > MAX_BYTES:
                    _clips.popitem(last=False)
        return data


def _account(session_id, account_id):
    # Use a fresh database check, never the request cookie or a remembered grant.
    if store := local_store():
        session = store.for_worker(session_id, account_id)
    else:
        session = LoginSession.objects.select_related('account').filter(
            pk=session_id, account_id=account_id, revoked_at__isnull=True,
            expires_at__gt=now(), account__is_active=True).first()
    if (session and session.account.role in ('admin', 'staff')
            and 'super-admin' in _accesses_of(session.account)):
        return session.account
    return None


def _changes(known):
    """Read only completed, eligible reports. Fetch text only for changed transcripts."""
    with reports.reader('sessions') as db:
        rows = reports.authorised_rows(db, counts=True)
        if not rows:
            known.clear()
            return []
        versions = db.execute("""
            select t.meeting_id,t.id,t.status,t.updated_at,v.updated_at media_updated
            from public.meeting_transcripts t
            left join kbc_quality_media.transcripts v on v.id=t.id::text
            where t.meeting_id=any(%s) order by t.meeting_id,t.id
        """, ([row['meeting_id'] for row in rows],)).fetchall()
        by_meeting = {}
        for version in versions:
            by_meeting.setdefault(version['meeting_id'], []).append(version)
        keys = {r['ref']: digest(r['actual'], r['learner_name'], by_meeting.get(r['meeting_id'])) for r in rows}
        for key in known.keys() - keys.keys():
            del known[key]
        changed = [r for r in rows if known.get(r['ref']) != keys[r['ref']]]
        return [(keys[p['key']], p['key'], [m['quoteKey'] for m in p['items']])
                for p in reports.matched_passages(db, changed) if p['state'] == 'ready']


def _scan(session_id, account_id, known):
    from .excerpts import preview
    from .views import actor_id
    if not _account(session_id, account_id):
        return False
    for revision, key, quotes in _changes(known):
        complete = True
        for quote in quotes:
            account = _account(session_id, account_id)
            if not account:
                return False
            params = {'key': key, 'quote': quote}
            request = SimpleNamespace(login_account=account, login_session=SimpleNamespace(pk=session_id),
                                      GET=params)
            try:
                preview(actor_id(account), params, None, stream=True, coach_request=request,
                        storage_action='prepare')
            except Exception as exc:
                complete = False
                logger.warning('Automatic moment preparation failed (%s)',
                               exc.code if isinstance(exc, Blocked) else type(exc).__name__)
        if complete:
            known[key] = revision
    return True


def _watch(session_id, account_id):
    known = {}
    try:
        while True:
            try:
                if not _scan(session_id, account_id, known):
                    break
            except Exception as exc:
                logger.warning('New Era completion check failed (%s)', type(exc).__name__)
            finally:
                connections.close_all()
            time.sleep(POLL_SECONDS)
    finally:
        with _guard:
            _sessions.discard(session_id)
            for key in list(_clips):
                if key[0] == session_id:
                    del _clips[key]


def start(request):
    session = getattr(request, 'login_session', None)
    require(session and session.pk and session.account_id == request.login_account.pk, 'inaccessible', 403)
    with _guard:
        if session.pk in _sessions:
            return
        require(len(_sessions) < 4, 'clip_busy', 503)
        worker = threading.Thread(target=_watch, args=(session.pk, session.account_id),
                                  name='new-era-moments', daemon=True)
        _sessions.add(session.pk)
        try:
            worker.start()
        except RuntimeError:
            _sessions.discard(session.pk)
            raise
