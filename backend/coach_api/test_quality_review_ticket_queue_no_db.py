"""Synthetic Quality review ticket queue checks without a database or Ticketing service."""
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import patch
import json
import uuid

from django.test import SimpleTestCase

from .quality_review_store import save_review
from .quality_review_tickets import process
from learner_api.assistant_conversations import AssistantConversationSyncError


class _Result:
    rowcount = 1

    def __init__(self, value=None):
        self.value = value

    def fetchone(self):
        return self.value


class _Connection:
    def __init__(self, current=None):
        self.current = current
        self.job = None
        self.writes = []

    def execute(self, statement, params):
        if 'SELECT request_hash,actor,payload' in statement:
            return _Result()
        if 'SELECT id,version,payload FROM lms_quality.review' in statement:
            return _Result(self.current)
        if 'SELECT t.review_id,t.ticket_id' in statement:
            return _Result(self.job)
        self.writes.append((statement, params))
        return _Result()


@contextmanager
def _connected(connection, *, write=False):
    yield connection


def _snapshot(ratings, status='completed'):
    return {
        'identity': 'synthetic-review', 'status': status,
        'coach': {'email': 'coach@example.invalid'},
        'learner': {'id': 'synthetic', 'name': 'Synthetic Learner'},
        'meeting': {'startsAt': '2026-11-30T10:00:00Z', 'endsAt': '2026-11-30T11:00:00Z'},
        'form': {'images': {}, 'criteria': {
            f'criterion-{index}': {'rating': rating} for index, rating in enumerate(ratings)
        }},
    }


class QualityReviewTicketQueueTests(SimpleTestCase):
    def _save(self, ratings, current=None, status='completed'):
        connection = _Connection(current)
        with patch('coach_api.quality_review_store.connect', side_effect=lambda **kwargs: _connected(connection, **kwargs)):
            saved = save_review(_snapshot(ratings, status), expected=current['version'] if current else 0,
                                request_id=str(uuid.uuid4()), actor='synthetic-staff')
        queued = [params for statement, params in connection.writes if 'INSERT INTO lms_quality.review_ticket' in statement]
        return saved, queued

    def test_any_red_queues_one_ticket(self):
        for ratings in (['red'], ['red', 'amber'], ['red', 'green'],
                        ['red', 'amber', 'amber', 'green', 'green', 'gold', 'na']):
            with self.subTest(ratings=ratings):
                saved, queued = self._save(ratings)
                self.assertEqual(len(queued), 1)
                self.assertEqual(queued[0][0], saved['id'])

    def test_no_red_does_not_queue_a_ticket(self):
        for ratings in (['amber'], ['green'], ['gold', 'na'],
                        ['amber', 'green', 'gold', 'na']):
            with self.subTest(ratings=ratings):
                _, queued = self._save(ratings)
                self.assertEqual(queued, [])

    def test_draft_does_not_queue_a_ticket(self):
        _, queued = self._save(['red', 'red', 'green'], status='draft')
        self.assertEqual(queued, [])

    def test_editing_historical_completed_review_does_not_backfill(self):
        current = {'id': uuid.uuid4(), 'version': 1, 'payload': {'status': 'completed'}}
        _, queued = self._save(['red', 'red', 'green'], current)
        self.assertEqual(queued, [])

    def test_completing_an_existing_draft_queues_a_ticket(self):
        current = {'id': uuid.uuid4(), 'version': 1, 'payload': {'status': 'draft'}}
        _, queued = self._save(['red', 'red', 'green'], current)
        self.assertEqual(len(queued), 1)


class QualityReviewTicketSyncTests(SimpleTestCase):
    def setUp(self):
        self.connection = _Connection()
        self.review_id = uuid.uuid4()
        self.ticket_id = uuid.uuid4()
        now = datetime(2026, 11, 30, tzinfo=timezone.utc)
        self.job = {'review_id': self.review_id, 'ticket_id': self.ticket_id,
                    'state': 'pending', 'attempts': 0, 'error': '', 'ticket_data': {},
                    'requested_at': now, 'updated_at': now,
                    'payload': {'definition': {'title': 'Synthetic audit'}, 'meeting': {'title': 'Synthetic meeting'}}}

    def test_success_creates_one_ticket_with_review_identity(self):
        with patch('coach_api.quality_review_tickets.connect', side_effect=lambda **kwargs: _connected(self.connection, **kwargs)), \
                patch('coach_api.quality_review_tickets._job', return_value=self.job), \
                patch('coach_api.quality_review_tickets._save') as save, \
                patch('coach_api.quality_review_tickets.assistant_conversations.record_general_quality_ticket') as create:
            self.assertEqual(process(self.review_id), 'synced')
        ticket = create.call_args.kwargs['ticket']
        self.assertEqual(ticket['qualityReviewId'], str(self.review_id))
        self.assertEqual(ticket['id'], str(self.ticket_id))
        self.assertEqual(ticket['assignedTeam'], 'Quality Team')
        self.assertEqual(save.call_args.kwargs['state'], 'synced')

    def test_json_text_from_quality_store_is_decoded_before_synchronizing(self):
        self.connection.job = {**self.job, 'ticket_data': json.dumps(json.dumps(json.dumps({}))),
                               'payload': '{"definition":{"title":"Synthetic audit"},"meeting":{}}'}
        with patch('coach_api.quality_review_tickets.connect', side_effect=lambda **kwargs: _connected(self.connection, **kwargs)), \
                patch('coach_api.quality_review_tickets._save') as save, \
                patch('coach_api.quality_review_tickets.assistant_conversations.record_general_quality_ticket') as create:
            self.assertEqual(process(self.review_id), 'synced')
        ticket = create.call_args.kwargs['ticket']
        self.assertIsInstance(ticket, dict)
        self.assertEqual(ticket['qualityReviewId'], str(self.review_id))
        self.assertEqual(save.call_args.kwargs['state'], 'synced')

    def test_failed_ticketing_sync_keeps_a_retryable_job(self):
        with patch('coach_api.quality_review_tickets.connect', side_effect=lambda **kwargs: _connected(self.connection, **kwargs)), \
                patch('coach_api.quality_review_tickets._job', return_value=self.job), \
                patch('coach_api.quality_review_tickets.assistant_conversations.record_general_quality_ticket',
                      side_effect=AssistantConversationSyncError('synthetic failure')):
            self.assertEqual(process(self.review_id), 'failed')
        self.assertEqual(len(self.connection.writes), 1)
        statement, params = self.connection.writes[0]
        self.assertIn("state='failed'", statement)
        self.assertEqual(params[-1], self.review_id)
