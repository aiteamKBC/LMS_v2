"""Exercise the real login and session lifecycle without shared DB or network access."""
from datetime import timedelta
import json
import secrets
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from django.utils import timezone

from . import identity, local_preview, security, sessions, views
from .models import LoginAccount
from qms_api.video import auto_clips


@override_settings(DEBUG=True, SETTINGS_MODULE='config.quality_preview')
class PreviewLoginTests(SimpleTestCase):
    def setUp(self):
        self.store = local_preview.PreviewStore()
        self.enterContext(patch.object(local_preview, '_preview', self.store))
        self.factory = RequestFactory()
        self.password = secrets.token_urlsafe()
        self.account = LoginAccount(id=10, role='admin', subject_type='staff', subject_id=18,
                                    email='staff@example.invalid', updated_at=timezone.now(),
                                    password_hash=security.hash_password(self.password))
        self.enterContext(patch.object(identity, 'account_for_email', return_value=self.account))
        self.enterContext(patch.object(identity, 'account_payload', return_value={'id': 10}))
        self.enterContext(patch.object(security, '_throttle_mode', return_value='off'))
        self.lookup = self.enterContext(patch.object(LoginAccount.objects, 'filter'))
        self.lookup.return_value.first.return_value = self.account
        self.enterContext(patch.object(sessions, '_refresh_staff_role', return_value=None))
        self.grants = self.enterContext(patch.object(auto_clips, '_accesses_of', return_value={'super-admin'}))

    def login(self, password=None):
        return views.login(self.factory.post('/login_api/login/', json.dumps({
            'email': self.account.email, 'password': password or self.password,
        }), content_type='application/json', HTTP_X_REQUESTED_WITH='XMLHttpRequest'))

    def test_cookie_logout_and_worker_access(self):
        self.assertEqual(views.login(self.factory.post('/login_api/login/')).status_code, 403)
        response = self.login()
        self.assertEqual(response.status_code, 200)
        cookie = response.cookies[sessions.COOKIE_NAME]
        self.assertTrue(cookie['httponly'])
        self.assertIsNone(sessions.resolve_session(secrets.token_urlsafe()))
        request = self.factory.get('/login_api/me/')
        request.COOKIES[sessions.COOKIE_NAME] = cookie.value
        self.assertEqual(views.me(request).status_code, 200)
        self.lookup.assert_called_with(pk=self.account.pk, is_active=True)
        pk = request.login_session.pk
        self.assertIs(auto_clips._account(pk, 10), self.account)
        self.assertIsNone(auto_clips._account(pk, 11))
        self.grants.return_value = {'coach'}
        self.assertIsNone(auto_clips._account(pk, 10))
        self.grants.return_value = {'super-admin'}
        logout = self.factory.post('/login_api/logout/', HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        logout.COOKIES.update(request.COOKIES)
        self.assertEqual(views.logout(logout).status_code, 200)
        self.assertIsNone(sessions.resolve_session(cookie.value))
        self.assertIsNone(auto_clips._account(pk, 10))

    def test_wrong_password_lockout_and_source_lock(self):
        self.account.failed_attempts = security.LOCKOUT_THRESHOLD - 1
        self.assertEqual(self.login('incorrect').status_code, 423)
        self.assertEqual(self.login().status_code, 423)
        self.assertFalse(self.store.sessions)
        self.assertEqual(len(self.store.attempts), 2)
        self.store.failures.clear()
        self.account.locked_until = timezone.now() + timedelta(minutes=1)
        self.assertEqual(self.login().status_code, 423)

    def test_expiry_revocation_and_identity_changes(self):
        token, session, ttl = sessions.issue_session(self.account)
        with patch.object(timezone, 'now', return_value=session.created_at + timedelta(minutes=10)):
            self.assertIsNotNone(sessions.touch_session(session))
            self.assertEqual(sessions.resolve_session(token).expires_at, session.expires_at)
        with patch.object(timezone, 'now', return_value=session.expires_at + ttl):
            self.assertIsNone(sessions.resolve_session(token))
        token, _, _ = sessions.issue_session(self.account)
        self.account.password_set_at = timezone.now()
        self.assertIsNone(sessions.resolve_session(token))
        token, _, _ = sessions.issue_session(self.account)
        self.lookup.return_value.first.return_value = None
        self.assertIsNone(sessions.resolve_session(token))
        token, _, _ = sessions.issue_session(self.account)
        self.assertEqual(sessions.revoke_all_for_account(self.account), 1)
        self.assertIsNone(sessions.resolve_session(token))

    def test_disabled_outside_single_process_preview(self):
        with override_settings(DEBUG=False):
            self.assertIsNone(local_preview.local_store())
        with override_settings(SETTINGS_MODULE='config.settings'):
            self.assertIsNone(local_preview.local_store())
            with patch.object(self.account, 'save') as save:
                security.register_success(self.account)
                save.assert_called_once()
