"""Use the isolated reporting runner with synthetic login and response records."""
import json
import unittest
from types import SimpleNamespace

from django.core.management.base import CommandError
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext

from login.models import LoginAccount
from .learner_satisfaction import collection, detail
from .management.commands.import_learner_satisfaction import import_rows
from .models import Satisfaction


class SatisfactionTests(unittest.TestCase):
    def setUp(self):
        assert connection.vendor == 'sqlite' and connection.settings_dict['NAME'] == ':memory:'
        self.staff = LoginAccount.objects.create(subject_type='staff', subject_id=999, role='admin',
                                                 email='reviewer@example.invalid', is_active=True)
        self.addCleanup(self.staff.delete)
        self.addCleanup(Satisfaction.objects.all().delete)
        self.rows = [
            dict(event_id=i, case_id=i + 100, completed_at='2024-05-01T09:00:00+00:00',
                 via_call=i % 2 == 0, rating=i, answers={'note': f'Example comment {i}'})
            for i in range(1, 6)
        ]
        self.assertEqual(import_rows(self.rows, self.staff.pk, 5), 5)
        self.factory = RequestFactory()

    def call(self, pk=None, *, query=None, body=None, actor='owner', csrf=True):
        if body is None:
            request = self.factory.get('/', query)
        else:
            request = self.factory.post('/', body, content_type='application/json')
            if csrf:
                request.COOKIES['csrftoken'] = 'a' * 32
                request.META['HTTP_X_CSRFTOKEN'] = 'a' * 32
        request.login_account = self.staff if actor == 'owner' else actor
        return collection(request) if pk is None else detail(request, pk)

    def test_import_validation_and_replay_preserve_decisions(self):
        owner = self.staff.pk
        self.assertEqual(import_rows(self.rows, owner, 5), 0)
        for invalid in [{'rating': 0}, {'via_call': 'false'}, {'answers': {'email': 'excluded'}},
                        {'rating': True}, {'completed_at': '2024-01-01'}, {'case_id': 555}]:
            with self.assertRaises(CommandError):
                import_rows([{**self.rows[0], 'event_id': 9}, {**self.rows[1], **invalid}], owner, 2)
        with self.assertRaises(CommandError):
            import_rows(self.rows, owner + 99, 5)
        with self.assertRaises(CommandError):
            import_rows(self.rows * 2, owner, 10)
        self.assertEqual(Satisfaction.objects.count(), 5)

    def test_private_projection_and_scoring(self):
        with CaptureQueriesContext(connection) as queries:
            result = self.call()
        self.assertIn('no-store', result['Cache-Control'])
        self.assertNotIn(b'Example comment', result.content)
        self.assertFalse(any('"answers"' in q['sql'] for q in queries))
        data = json.loads(result.content)
        self.assertEqual([data[k] for k in ('negative', 'neutral', 'positive', 'open')], [2, 1, 2, 3])
        self.assertEqual([row['percentage'] for row in data['items']], [100, 75, 50, 25, 0])
        self.assertEqual(json.loads(self.call(3).content)['answers']['note'], 'Example comment 3')
        self.assertEqual(json.loads(self.call(query={'source': 'call', 'status': 'open'}).content)['total'], 1)
        self.assertEqual(json.loads(self.call(query={'source': 'without', 'band': 'neutral'}).content)['total'], 1)
        self.assertEqual(self.call(query={'page': '0'}).status_code, 400)

    def test_owner_access_and_csrf(self):
        other = SimpleNamespace(pk=self.staff.pk + 1, role='admin', subject_type='staff', is_active=True)
        self.assertEqual(self.call(actor=None).status_code, 401)
        self.assertEqual(self.call(actor=SimpleNamespace(role='learner')).status_code, 403)
        self.assertEqual(json.loads(self.call(actor=other, query={'owner': self.staff.pk}).content)['total'], 0)
        self.assertEqual(self.call(2, actor=other).status_code, 404)
        body = {'status': 'reviewed', 'version': 1}
        self.assertEqual(self.call(2, actor=other, body=body).status_code, 404)
        self.assertEqual(self.call(2, body=body, csrf=False).status_code, 403)
        self.assertEqual(self.call(4, body=body).status_code, 400)

    def test_versioned_follow_up(self):
        body = {'status': 'reviewed', 'version': 1}
        self.assertEqual(json.loads(self.call(3, body=body).content)['status'], 'reviewed')
        self.assertEqual(self.call(3, body=body).status_code, 409)
        self.assertEqual(import_rows(self.rows, self.staff.pk, 5), 0)
        self.assertEqual(json.loads(self.call(query={'status': 'reviewed'}).content)['total'], 1)
        self.assertEqual(self.call(3, body={'status': 'open', 'version': 2}).status_code, 200)
        item = Satisfaction.objects.get(pk=3)
        self.assertIsNone(item.reviewed_at)
        self.assertEqual([h['status'] for h in item.history], ['reviewed', 'open'])
