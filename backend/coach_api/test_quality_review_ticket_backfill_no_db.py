"""Synthetic backfill checks without a database or Ticketing service."""
from contextlib import contextmanager
from io import StringIO
from unittest.mock import patch
import json
import uuid

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from .quality_review_store import ReviewUnavailable

COMMAND = 'coach_api.management.commands.backfill_quality_review_tickets'


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class _Connection:
    def __init__(self, ids):
        self.ids = ids
        self.statements = []

    def execute(self, statement, params=None):
        self.statements.append(statement)
        if statement.lstrip().startswith('INSERT'):
            return _Rows([{'review_id': value} for value in self.ids])
        return _Rows([{'id': value} for value in self.ids])


class BackfillQualityReviewTicketTests(SimpleTestCase):
    def _run(self, ids, states):
        connection = _Connection(ids)

        @contextmanager
        def connected(**kwargs):
            yield connection
        out = StringIO()
        with patch(f'{COMMAND}.connect', side_effect=connected), \
                patch(f'{COMMAND}._verified_quality'), patch(f'{COMMAND}._verified_ticketing'), \
                patch(f'{COMMAND}.process', side_effect=states) as process:
            try:
                call_command('backfill_quality_review_tickets', '--apply', *[
                    f'--expected-{name}=x' for name in ('quality-project', 'quality-branch', 'ticketing-project', 'ticketing-branch')],
                    stdout=out)
                error = None
            except CommandError as raised:
                error = raised
        return json.loads(out.getvalue()), error, process, connection

    def test_one_failure_never_stops_the_run_and_names_the_retry_command(self):
        ids = [uuid.uuid4() for _ in range(3)]
        result, error, process, _ = self._run(ids, ['synced', ReviewUnavailable('lock'), 'synced'])
        self.assertEqual(process.call_count, 3)
        self.assertEqual(result, {'eligible': 3, 'queued': 3, 'synced': 2, 'failed': 1})
        self.assertIn('process_quality_review_tickets', str(error))

    def test_null_criteria_are_guarded_in_sql(self):
        _, error, _, connection = self._run([uuid.uuid4()], ['synced'])
        self.assertIsNone(error)
        self.assertTrue(all("jsonb_typeof(r.payload->'form'->'criteria')='object'" in statement
                            for statement in connection.statements))
        # Red or Amber both qualify for a backfilled ticket.
        self.assertTrue(all("IN ('red','amber')" in statement for statement in connection.statements))
