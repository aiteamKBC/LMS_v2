"""Request-local identity reuse; isolated settings, no database or network I/O."""
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.conf import settings
from django.db.models import QuerySet
from django.test import RequestFactory, SimpleTestCase

from login import api_gate, identity, sessions, views
from login.learner_enrolment import existing_learner_record
from learner_api.models import EnrolmentUser


class IdentityReadTests(SimpleTestCase):
    def setUp(self):
        assert settings.COACH_TEST_MODE
        assert all(value['ENGINE'] == 'django.db.backends.sqlite3' for value in settings.DATABASES.values())
        self.enterContext(patch('socket.socket', side_effect=AssertionError('Network forbidden')))
        self.account = SimpleNamespace(id=7, subject_id=11, subject_type='staff', role='staff',
            email='staff@example.invalid', display_name='Staff', has_password=True, last_login_at=None,
            save=Mock())
        self.row = SimpleNamespace(pk=11, position='Coach', access='coach', access_extra='tutor')
        self.staff = self.enterContext(patch('learner_api.models.StaffUser.objects'))
        self.staff.filter.return_value.only.return_value.first.return_value = self.row
        self.resolve = self.enterContext(patch.object(sessions, 'resolve_session',
            return_value=SimpleNamespace(account=self.account)))
        self.touch = self.enterContext(patch.object(sessions, 'touch_session', return_value=None))
        self.linked_learner = self.enterContext(patch('login.learner_enrolment.existing_learner_record', return_value=None))

    def request(self):
        return RequestFactory().get('/login_api/me/')

    def test_me_reuses_the_fresh_grant_row_without_another_subject_read(self):
        request = self.request()
        sessions.authenticate_request(request)
        with patch.object(identity, 'fetch_subject', side_effect=AssertionError('Duplicate subject read')):
            response = views.me(request)
        expected = identity.account_payload(self.account, subject=self.row)
        self.assertEqual(json.loads(response.content), {'user': expected})
        self.staff.filter.assert_called_once_with(pk=11)
        self.touch.assert_called_once()
        self.resolve.assert_called_once()
        self.linked_learner.assert_called_with(self.account.email, identity_only=True)

    def test_a_new_request_rechecks_grants_and_immediately_reflects_demotion(self):
        self.account.role = 'admin'
        self.row.access = 'super-admin'
        first = self.request()
        sessions.authenticate_request(first)
        self.assertEqual(json.loads(views.me(first).content)['user']['role'], 'admin')
        self.row = SimpleNamespace(pk=11, position='Coach', access='coach', access_extra='')
        self.staff.filter.return_value.only.return_value.first.return_value = self.row
        second = self.request()
        sessions.authenticate_request(second)
        data = json.loads(views.me(second).content)['user']
        self.assertEqual(data['role'], 'staff')
        self.assertEqual(data['accesses'], ['coach'])
        self.assertEqual(self.staff.filter.call_count, 2)
        self.account.save.assert_called_once_with(update_fields=['role', 'updated_at'])

    def test_me_without_a_request_subject_still_fetches_its_own_subject(self):
        request = self.request()
        request.login_account = self.account
        with patch.object(identity, 'fetch_subject', return_value=self.row) as fetch:
            response = views.me(request)
        self.assertEqual(response.status_code, 200)
        fetch.assert_called_once_with('staff', 11)

    def test_a_missing_staff_row_cannot_reuse_a_previous_requests_grants(self):
        first = self.request()
        sessions.authenticate_request(first)
        self.staff.filter.return_value.only.return_value.first.return_value = None
        second = self.request()
        sessions.authenticate_request(second)
        self.assertIsNone(second.login_staff_subject)
        refused = api_gate.refusal_for('/coach_api/coach/dashboard', self.account)
        self.assertEqual(refused.status_code, 503)
        self.assertEqual(json.loads(refused.content)['code'], 'session_unavailable')

    def test_anonymous_me_still_rejects_access(self):
        self.resolve.return_value = None
        response = views.me(self.request())
        self.assertEqual(response.status_code, 401)
        self.staff.filter.assert_not_called()
        self.touch.assert_not_called()

    def test_learner_and_employer_keep_their_own_identity_lookup(self):
        cases = [
            ('learner', SimpleNamespace(learner_type='commercial', programme='Synthetic programme', aptem_id=None)),
            ('learner', SimpleNamespace(learner_type='apprenticeship', programme='Synthetic programme', aptem_id=None)),
            ('employer', SimpleNamespace(employer_group_ids=[12])),
        ]
        for kind, subject in cases:
            with self.subTest(kind=kind):
                self.account.subject_type = self.account.role = kind
                request = self.request()
                with patch.object(identity, 'fetch_subject', return_value=subject) as ownership:
                    sessions.authenticate_request(request)
                ownership.assert_called_once_with(kind, 11)
                with patch.object(identity, 'fetch_subject', return_value=subject) as fetch:
                    response = views.me(request)
                self.assertEqual(json.loads(response.content),
                                 {'user': identity.account_payload(self.account, subject=subject)})
                fetch.assert_called_once_with(kind, 11)
                self.assertIsNone(request.login_staff_subject)
        self.staff.filter.assert_not_called()

    def test_linked_learner_route_uses_only_id_and_kind_for_both_learner_types(self):
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                # Any accidental use of another field would try a forbidden DB
                # read instead of silently fetching a complete enrolment row.
                self.linked_learner.return_value = EnrolmentUser.from_db('enrolment', ['id', 'learner_type'], [23, kind])
                request = self.request()
                sessions.authenticate_request(request)
                user = json.loads(views.me(request).content)['user']
                self.assertEqual(user['learnerRecordId'], 23)
                self.assertEqual(user['learnerRecordKind'], kind)
                self.assertEqual(user['accessWorkspaces'][-1]['home'], f'/workspace/learner/{kind}/23')


class LearnerIdentityProjectionTests(SimpleTestCase):
    def test_compact_lookup_projects_two_columns_but_keeps_the_same_email_scope(self):
        queries = []
        def first(queryset):
            sql, params = queryset.query.get_compiler(using='enrolment').as_sql()
            queries.append((sql, params))
            return None
        with patch.object(QuerySet, 'first', first):
            existing_learner_record(' STAFF@example.invalid ', identity_only=True)
            existing_learner_record(' STAFF@example.invalid ')
        compact, full = queries
        select = compact[0].split(' FROM ')[0]
        self.assertIn('"id"', select)
        self.assertIn('"Learner_type"', select)
        self.assertEqual(select.count(','), 1)
        self.assertEqual(compact[0].split(' WHERE ')[1], full[0].split(' WHERE ')[1])
        self.assertEqual(compact[1], full[1])
        self.assertEqual(compact[1], ('staff@example.invalid',))
