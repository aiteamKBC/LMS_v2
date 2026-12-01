"""Fail-closed ownership checks without database or external side effects."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from django.utils import timezone

from . import services, sessions


class IdentityOwnershipSecurityTests(SimpleTestCase):
    def test_existing_session_without_owner_is_rejected(self):
        account = SimpleNamespace(subject_type='learner', subject_id=257)
        session = SimpleNamespace(
            account=account, account_id=7, pk=9, remember=False,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        request = RequestFactory().get('/login_api/me/')
        request.COOKIES[sessions.COOKIE_NAME] = 'synthetic-token'
        with patch.object(sessions, 'resolve_session', return_value=session), \
             patch('login.identity.fetch_subject', return_value=None), \
             patch.object(sessions, '_event') as event:
            self.assertIsNone(sessions.authenticate_request(request))
        event.assert_called_once_with('session.rejected', session, reason='missing_subject')

    def test_default_password_setup_requires_live_owner(self):
        account = SimpleNamespace(
            subject_type='learner', subject_id=257, has_password=False,
            is_active=True,
        )
        with patch('login.identity.account_for_email', return_value=account), \
             patch('login.security.is_locked', return_value=False), \
             patch.object(services, 'fetch_subject', return_value=None), \
             patch.object(services, '_delivered_invitation') as delivered:
            self.assertIsNone(services.default_password_setup('orphan@example.test'))
        delivered.assert_not_called()
