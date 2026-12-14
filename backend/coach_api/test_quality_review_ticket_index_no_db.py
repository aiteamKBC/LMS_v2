"""Quality ticket list contract with mocked storage and no external calls."""
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
import json

from django.test import RequestFactory, SimpleTestCase

from learner_api.constants import ACCESS_CURRICULUM

from .quality_review_tickets import collection


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class _Connection:
    def __init__(self, rows):
        self.rows = rows
        self.query = None
        self.params = None

    def execute(self, query, params):
        self.query, self.params = query, params
        return _Result(self.rows)


class QualityReviewTicketIndexTests(SimpleTestCase):
    def test_lists_only_coaching_ticket_metadata_with_pagination(self):
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        first, second = uuid4(), uuid4()
        rows = [{
            'review_id': identity, 'state': 'synced', 'form_title': 'Monthly Coaching',
            'coach_name': 'Synthetic Coach', 'learner_name': 'Synthetic Learner',
            'meeting_starts_at': '2026-11-30T10:00:00Z', 'requested_at': now,
        } for identity in (first, second)]
        connection = _Connection(rows)
        summary = {str(first): {'id': 'ticket-1', 'publicId': 'KBC-1', 'status': 'Open',
                                'notesCount': 1, 'notes': [{'body': 'Private note'}],
                                'filesCount': 2, 'files': [{'filename': 'private.pdf'}]}}
        request = RequestFactory().get('/coach_api/coaching-recordings/quality/tickets?index=1&offset=0&pageSize=1')
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')), \
                patch('login.permissions._accesses_of', return_value={ACCESS_CURRICULUM}), \
                patch('coach_api.quality_review_tickets.connect', return_value=nullcontext(connection)), \
                patch('coach_api.quality_review_tickets._summaries', return_value=summary):
            response = collection(request)

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload['nextOffset'], 1)
        self.assertEqual(len(payload['tickets']), 1)
        self.assertEqual(payload['tickets'][0]['reviewId'], str(first))
        self.assertEqual(payload['tickets'][0]['formTitle'], 'Monthly Coaching')
        self.assertNotIn('notes', payload['tickets'][0]['ticket'])
        # Evidence is what was added on the ticket: counts only, never note bodies or file names.
        self.assertNotIn('files', payload['tickets'][0]['ticket'])
        self.assertEqual(payload['tickets'][0]['ticket']['filesCount'], 2)
        self.assertEqual(payload['tickets'][0]['ticket']['notesCount'], 1)
        self.assertNotIn('evidence', payload['tickets'][0])
        self.assertEqual(connection.params, [2, 0])
        self.assertIn("coalesce(r.payload->>'scope','coaching')='coaching'", connection.query)
        self.assertEqual(response['Cache-Control'], 'private, no-store')

    def test_rejects_invalid_pages_and_forbidden_roles(self):
        factory = RequestFactory()
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')), \
                patch('login.permissions._accesses_of', return_value={ACCESS_CURRICULUM}):
            response = collection(factory.get('/coach_api/coaching-recordings/quality/tickets?index=1&pageSize=0'))
        self.assertEqual(response.status_code, 400)
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='learner')):
            response = collection(factory.get('/coach_api/coaching-recordings/quality/tickets?index=1'))
        self.assertEqual(response.status_code, 403)
