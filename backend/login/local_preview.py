"""Volatile auth state for the loopback-only Quality Hub settings.

Only session metadata and login attempts live here. Every request re-reads
the active account and follows the normal staff permission checks.
"""
from collections import deque
from copy import copy
from datetime import timedelta
from itertools import count
from threading import RLock

from django.conf import settings
from django.utils import timezone


def local_store():
    if settings.DEBUG and getattr(settings, 'SETTINGS_MODULE', '') == 'config.quality_preview':
        return _preview
    return None


class PreviewStore:
    def __init__(self):
        self.lock = RLock()
        self.ids = count(-1, -1)
        self.sessions = {}
        self.failures = {}
        self.attempts = deque()

    def locked(self, account):
        with self.lock:
            _, until = self.failures.get(account.pk, (0, None))
            return bool(until and until > timezone.now())

    def failure(self, account, duration):
        with self.lock:
            previous, _ = self.failures.get(account.pk, (0, None))
            attempts = max(previous, account.failed_attempts or 0) + 1
            minutes = duration(attempts)
            until = timezone.now() + timedelta(minutes=minutes) if minutes else None
            self.failures[account.pk] = (attempts, until)
            return minutes

    def success(self, account):
        with self.lock:
            self.failures.pop(account.pk, None)

    def audit(self, event, email, succeeded, reason, ip):
        from .security import THROTTLE_WINDOW
        with self.lock:
            now = timezone.now()
            while self.attempts and self.attempts[0][0] < now - THROTTLE_WINDOW:
                self.attempts.popleft()
            self.attempts.append((now, event, (email or '').strip().lower(), succeeded, reason, ip))

    def failed_emails(self, ip, since):
        from .models import EVENT_LOGIN
        with self.lock:
            return {email for at, event, email, ok, reason, addr in self.attempts
                    if event == EVENT_LOGIN and not ok and at >= since and addr == ip
                    and reason not in ('ip_throttled', 'default_password_setup')}

    @staticmethod
    def _identity(account):
        return (account.subject_type, account.subject_id, account.password_set_at, account.updated_at)

    def issue(self, account, **fields):
        from .models import LoginSession
        with self.lock:
            now = timezone.now()
            self.sessions = {k: v for k, v in self.sessions.items() if v[0].expires_at > now}
            session = LoginSession(id=next(self.ids), account_id=account.pk, created_at=now, **fields)
            self.sessions[session.token_hash] = (session, self._identity(account))
            result = copy(session)
            result.account = account
            return result

    def resolve(self, token_hash):
        from .models import LoginAccount
        with self.lock:
            entry = self.sessions.get(token_hash)
            if not entry:
                return None
            if entry[0].expires_at <= timezone.now():
                del self.sessions[token_hash]
                return None
            session, identity = entry
        account = LoginAccount.objects.filter(pk=session.account_id, is_active=True).first()
        with self.lock:
            if self.sessions.get(token_hash) is not entry or session.expires_at <= timezone.now():
                return None
            if not account or identity != self._identity(account):
                self.sessions.pop(token_hash, None)
                return None
            result = copy(session)
            result.account = account
            return result

    def for_worker(self, session_id, account_id):
        with self.lock:
            token = next((k for k, (s, _) in self.sessions.items()
                          if s.pk == session_id and s.account_id == account_id), None)
        return self.resolve(token) if token else None

    def touch(self, session, now, target):
        with self.lock:
            entry = self.sessions.get(session.token_hash)
            if not entry or entry[0].expires_at <= now:
                return None
            stored = entry[0]
            stored.last_seen_at = session.last_seen_at = now
            if stored.expires_at < target:
                stored.expires_at = session.expires_at = target
                return target
            return None

    def revoke(self, session):
        with self.lock:
            self.sessions.pop(session.token_hash, None)

    def revoke_all(self, account, except_session_id):
        with self.lock:
            keys = [k for k, (s, _) in self.sessions.items()
                    if s.account_id == account.pk and s.pk != except_session_id]
            for key in keys:
                del self.sessions[key]
            return len(keys)


_preview = PreviewStore()
