"""Synthetic Quality review ticket queue checks without a database or Ticketing service."""
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import patch
import json
import uuid

from django.test import SimpleTestCase

from .quality_review_store import needs_quality_ticket, save_review
from . import quality_review_tickets as tickets
from .quality_review_tickets import process
from learner_api.assistant_conversations import AssistantConversationSyncError


class _Result:
    rowcount = 1

    def __init__(self, value=None):
        self.value = value

    def fetchone(self):
        return self.value


class _Connection:
    def __init__(self, current=None, ticket_table=True):
        self.current = current
        self.job = None
        self.writes = []
        self.ticket_table = ticket_table

    def execute(self, statement, params):
        if 'to_regclass' in statement:
            return _Result({'ready': self.ticket_table})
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
    def _save(self, ratings, current=None, status='completed', ticket_table=True, **extra):
        connection = _Connection(current, ticket_table)
        with patch('coach_api.quality_review_store.connect', side_effect=lambda **kwargs: _connected(connection, **kwargs)):
            saved = save_review({**_snapshot(ratings, status), **extra}, expected=current['version'] if current else 0,
                                request_id=str(uuid.uuid4()), actor='synthetic-staff')
        queued = [params for statement, params in connection.writes if 'INSERT INTO lms_quality.review_ticket' in statement]
        return saved, queued

    def test_any_red_or_amber_queues_one_ticket(self):
        for ratings in (['red'], ['red', 'amber'], ['red', 'green'],
                        ['red', 'amber', 'amber', 'green', 'green', 'gold', 'na'],
                        ['amber'], ['amber', 'green', 'gold', 'na']):
            with self.subTest(ratings=ratings):
                saved, queued = self._save(ratings)
                self.assertEqual(len(queued), 1)
                self.assertEqual(queued[0][0], saved['id'])

    def test_no_red_or_amber_does_not_queue_a_ticket(self):
        for ratings in (['green'], ['gold', 'na'], ['green', 'gold', 'na'], ['na'], []):
            with self.subTest(ratings=ratings):
                _, queued = self._save(ratings)
                self.assertEqual(queued, [])

    def test_draft_does_not_queue_a_ticket(self):
        _, queued = self._save(['red', 'red', 'green'], status='draft')
        self.assertEqual(queued, [])

    def test_red_added_to_an_already_completed_review_queues_a_ticket(self):
        current = {'id': uuid.uuid4(), 'version': 1, 'payload': {'status': 'completed'}}
        _, queued = self._save(['red', 'green'], current)
        # ON CONFLICT DO NOTHING keeps it to one ticket per review.
        self.assertEqual(len(queued), 1)

    def test_teaching_review_never_queues_a_ticket(self):
        _, queued = self._save(['red'], scope='teaching')
        self.assertEqual(queued, [])

    def test_missing_ticket_table_still_saves_the_audit(self):
        with self.assertLogs('coach_api.quality_review_store', 'WARNING'):
            saved, queued = self._save(['red'], ticket_table=False)
        self.assertEqual(queued, [])
        self.assertEqual(saved['status'], 'completed')

    def test_null_or_invalid_criteria_never_qualify(self):
        for form in ({'criteria': None}, {'criteria': []}, {}, None):
            with self.subTest(form=form):
                self.assertFalse(needs_quality_ticket(form))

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

    def test_teaching_job_is_skipped_without_creating_a_ticket(self):
        with patch('coach_api.quality_review_tickets.connect', side_effect=lambda **kwargs: _connected(self.connection, **kwargs)), \
                patch('coach_api.quality_review_tickets._job', return_value={**self.job, 'review_scope': 'teaching'}), \
                patch('coach_api.quality_review_tickets.assistant_conversations.record_general_quality_ticket') as create:
            self.assertEqual(process(self.review_id), 'skipped')
        create.assert_not_called()

    def test_locked_job_reports_busy_instead_of_waiting(self):
        with patch('coach_api.quality_review_tickets.connect', side_effect=lambda **kwargs: _connected(self.connection, **kwargs)), \
                patch('coach_api.quality_review_tickets._job', side_effect=[None, self.job]) as job, \
                patch('coach_api.quality_review_tickets.assistant_conversations.record_general_quality_ticket') as create:
            self.assertEqual(process(self.review_id), 'busy')
        self.assertTrue(job.call_args_list[0].kwargs['skip_locked'])
        create.assert_not_called()

    def test_unsynced_ticket_uses_the_latest_review_snapshot(self):
        stale = {'id': str(self.ticket_id), 'title': 'Quality review: Old title', 'description': 'old'}
        payload = {'definition': {'title': 'Monthly Coaching'}, 'meeting': {'title': 'Check-in', 'startsAt': '2026-07-01T09:30:00Z'},
                   'learner': {'name': 'Synthetic Learner'}, 'coach': {'name': 'Synthetic Coach', 'email': 'c@example.invalid'}}
        with patch('coach_api.quality_review_tickets.connect', side_effect=lambda **kwargs: _connected(self.connection, **kwargs)), \
                patch('coach_api.quality_review_tickets._job', return_value={**self.job, 'state': 'failed', 'ticket_data': stale, 'payload': payload}), \
                patch('coach_api.quality_review_tickets._save'), \
                patch('coach_api.quality_review_tickets.assistant_conversations.record_general_quality_ticket') as create:
            self.assertEqual(process(self.review_id), 'synced')
        ticket = create.call_args.kwargs['ticket']
        self.assertEqual(ticket['title'], 'Quality review: Monthly Coaching · Synthetic Learner')
        for text in ('Learner: Synthetic Learner', 'Coach: Synthetic Coach', 'Meeting: Check-in',
                     'Meeting date: 01 Jul 2026 10:30 (UK time)'):
            self.assertIn(text, ticket['description'])


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class _ListConnection:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, statement, params):
        return _Rows(self.rows)


class QualityReviewTicketRetryTests(SimpleTestCase):
    def test_one_job_error_never_stops_the_batch(self):
        rows = [{'review_id': uuid.uuid4()} for _ in range(4)]
        with patch('coach_api.quality_review_tickets.connect', side_effect=lambda **kwargs: _connected(_ListConnection(rows))), \
                patch('coach_api.quality_review_tickets.process',
                      side_effect=['synced', tickets.ReviewUnavailable('lock'), 'busy', 'synced']), \
                self.assertLogs('coach_api.quality_review_tickets', 'WARNING'):
            result = tickets.retry_pending()
        self.assertEqual(result, {'synced': 2, 'failed': 1, 'busy': 1, 'deferred': 0})

    def test_time_budget_defers_remaining_jobs(self):
        rows = [{'review_id': uuid.uuid4()} for _ in range(3)]
        with patch('coach_api.quality_review_tickets.connect', side_effect=lambda **kwargs: _connected(_ListConnection(rows))), \
                patch('coach_api.quality_review_tickets.process', return_value='synced') as process_job:
            result = tickets.retry_pending(budget_seconds=0)
        process_job.assert_not_called()
        self.assertEqual(result['deferred'], 3)

    def test_background_retry_runs_at_most_once_per_interval(self):
        started = []
        with patch.object(tickets, '_retry_state', {'last': None}), \
                patch('coach_api.quality_review_tickets.threading.Thread') as thread:
            thread.return_value.start.side_effect = lambda: started.append(True)
            tickets._retry_soon()
            tickets._retry_soon()
            tickets._retry_lock.release()
        self.assertEqual(len(started), 1)


class QualityReviewTicketStateTests(SimpleTestCase):
    def test_lock_contention_reports_pending_not_failed(self):
        from .quality_review_api import ticket_state
        saved = {'id': str(uuid.uuid4()), 'status': 'completed', 'form': {'criteria': {'a': {'rating': 'red'}}}}
        for state, expected in (('busy', 'pending'), ('synced', 'synced'), ('failed', 'failed'), ('skipped', None)):
            with self.subTest(state=state), patch('coach_api.quality_review_tickets.process', return_value=state):
                self.assertEqual(ticket_state(saved), expected)
        with patch('coach_api.quality_review_tickets.process') as process_job:
            self.assertIsNone(ticket_state({**saved, 'scope': 'teaching'}))
            self.assertIsNone(ticket_state({**saved, 'status': 'draft'}))
        process_job.assert_not_called()

    def test_amber_only_review_starts_ticket_synchronization(self):
        from .quality_review_api import ticket_state
        saved = {'id': str(uuid.uuid4()), 'status': 'completed',
                 'form': {'criteria': {'a': {'rating': 'amber'}}}}
        with patch('coach_api.quality_review_tickets.process', return_value='synced') as process_job:
            self.assertEqual(ticket_state(saved), 'synced')
        process_job.assert_called_once()

    def test_green_only_review_does_not_start_ticket_synchronization(self):
        from .quality_review_api import ticket_state
        saved = {'id': str(uuid.uuid4()), 'status': 'completed',
                 'form': {'criteria': {'a': {'rating': 'green'}, 'b': {'rating': 'gold'}}}}
        with patch('coach_api.quality_review_tickets.process', return_value='synced') as process_job:
            self.assertIsNone(ticket_state(saved))
        process_job.assert_not_called()


def _synced(review_id=None, status='open', has_red=True, has_concern=True, review_status='completed'):
    review_id = review_id or uuid.uuid4()
    ticket_id = uuid.uuid4()
    now = datetime(2026, 11, 30, tzinfo=timezone.utc)
    return {'review_id': review_id, 'ticket_id': ticket_id, 'state': 'synced', 'attempts': 1, 'error': '',
            'requested_at': now, 'updated_at': now, 'review_status': review_status,
            'has_red': has_red, 'has_concern': has_concern,
            'ticket_data': {'id': str(ticket_id), 'qualityReviewId': str(review_id), 'qualityStorage': 'quality_review',
                            'assignedTeam': 'Quality Team', 'status': status, 'lastUpdate': 'stamp'}}


def _portal(status='Open'):
    return {'pk': 1, 'publicId': 'KBC-000001', 'status': status, 'updatedAt': 'u', 'pending': None}


class QualityReviewTicketSummaryTests(SimpleTestCase):
    def test_missing_ticketing_row_marks_only_that_ticket_unavailable(self):
        good, missing = _synced(), _synced()
        portal = {good['ticket_data']['id']: _portal()}
        with patch('coach_api.quality_review_tickets._portal_rows', return_value=portal), \
                patch('coach_api.quality_review_tickets._persist_reconciled'):
            result = tickets._summaries([good, missing])
        self.assertEqual(result[str(good['review_id'])]['status'], 'Open')
        self.assertEqual(result[str(missing['review_id'])]['status'], 'unavailable')
        self.assertTrue(result[str(missing['review_id'])]['unavailable'])

    def test_unidentifiable_ticket_falls_back_to_per_ticket_reads(self):
        good, bad = _synced(), _synced()

        def rows(ids, **kwargs):
            if bad['ticket_data']['id'] in ids:
                raise tickets.support.TicketError('The linked Quality ticket could not be identified.', 409)
            return {identity: _portal() for identity in ids}
        with patch('coach_api.quality_review_tickets._portal_rows', side_effect=rows), \
                patch('coach_api.quality_review_tickets._persist_reconciled'), \
                self.assertLogs('coach_api.quality_review_tickets', 'WARNING'):
            result = tickets._summaries([good, bad])
        self.assertEqual(result[str(good['review_id'])]['status'], 'Open')
        self.assertEqual(result[str(bad['review_id'])]['status'], 'unavailable')

    def test_invalid_local_data_marks_only_that_ticket_unavailable(self):
        good, broken = _synced(), {**_synced(), 'ticket_data': 'not json'}
        pending = {**_synced(), 'state': 'failed', 'ticket_data': {}}
        with patch('coach_api.quality_review_tickets._portal_rows', return_value={good['ticket_data']['id']: _portal()}), \
                patch('coach_api.quality_review_tickets._persist_reconciled'):
            result = tickets._summaries([good, broken, pending])
        self.assertEqual(result[str(good['review_id'])]['status'], 'Open')
        self.assertEqual(result[str(broken['review_id'])]['status'], 'unavailable')
        self.assertTrue(result[str(pending['review_id'])]['automationPending'])

    def test_unavailable_summary_from_ticketing_contract_is_kept(self):
        row = _synced()
        remote = {**_portal('unavailable')}
        with patch('coach_api.quality_review_tickets._portal_rows', return_value={row['ticket_data']['id']: remote}), \
                patch('coach_api.quality_review_tickets._persist_reconciled') as persist:
            summary = tickets._summaries([row])[str(row['review_id'])]
        self.assertEqual(summary['status'], 'unavailable')
        persist.assert_called_once_with([])

    def test_flags_distinguish_amber_from_cleared_concerns(self):
        row = _synced(has_red=False, has_concern=True, review_status='draft')
        with patch('coach_api.quality_review_tickets._portal_rows', return_value={row['ticket_data']['id']: _portal()}), \
                patch('coach_api.quality_review_tickets._persist_reconciled'):
            summary = tickets._summaries([row])[str(row['review_id'])]
        self.assertTrue(summary['redCleared'])
        self.assertFalse(summary['concernCleared'])
        self.assertEqual(summary['reviewStatus'], 'draft')
        row['has_concern'] = False
        with patch('coach_api.quality_review_tickets._portal_rows', return_value={row['ticket_data']['id']: _portal()}), \
                patch('coach_api.quality_review_tickets._persist_reconciled'):
            summary = tickets._summaries([row])[str(row['review_id'])]
        self.assertTrue(summary['concernCleared'])

    def test_ticketing_closure_is_reconciled_into_the_local_copy(self):
        row = _synced(status='open')
        with patch('coach_api.quality_review_tickets._portal_rows', return_value={row['ticket_data']['id']: _portal('Closed')}), \
                patch('coach_api.quality_review_tickets._persist_reconciled') as persist:
            summary = tickets._summaries([row])[str(row['review_id'])]
        self.assertEqual(summary['status'], 'Closed')
        persist.assert_called_once_with([(str(row['review_id']), str(row['ticket_id']), 'closed')])

    def test_reconciliation_waits_for_an_unfinished_lms_status_change(self):
        ticket = {'status': 'open'}
        self.assertFalse(tickets._reconcile(ticket, {'status': 'Closed', 'pending': {'requestId': 'r'}}))
        self.assertEqual(ticket['status'], 'open')


class QualityReviewTicketSyncRetryTests(SimpleTestCase):
    def _sync(self, state, process_result):
        actor = type('Actor', (), {'pk': 1})()
        queued = {**_synced(), 'state': state, 'ticket_data': {}, 'review_scope': 'coaching'}
        body = {'action': 'sync', 'requestId': str(uuid.uuid4()), 'expectedVersion': 'b' * 64}
        with patch('coach_api.quality_review_tickets.connect', side_effect=lambda **kwargs: _connected(_Connection())), \
                patch('coach_api.quality_review_tickets._job', return_value=queued), \
                patch('coach_api.quality_review_tickets.process', return_value=process_result) as process_job, \
                patch('coach_api.quality_review_tickets._read_detail', return_value={'status': 'Open'}):
            return tickets._update(queued['review_id'], body, actor), process_job

    def test_retry_ignores_a_version_that_only_changed_attempts(self):
        result, process_job = self._sync('failed', 'synced')
        self.assertEqual(result, {'status': 'Open'})
        process_job.assert_called_once()

    def test_busy_retry_is_reported_as_in_progress(self):
        with self.assertRaisesMessage(tickets.support.TicketError, 'already running'):
            self._sync('pending', 'busy')
