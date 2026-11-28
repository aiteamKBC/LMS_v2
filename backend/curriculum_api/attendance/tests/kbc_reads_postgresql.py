"""Actual old/new KBC SELECTs on local synthetic tables, never FDWs or real KBC."""
from contextlib import contextmanager
from datetime import date
import os
from pathlib import Path
import socket
import unittest
from unittest.mock import patch

import psycopg
from django.db import connection, connections

from curriculum_api.attendance.infrastructure import kbc_reads as reads, kbc_source as source
from curriculum_api.attendance.tests.kbc_read_oracle import original_namespace


class KbcReadsPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        assert [name for _, name in socket.if_nameindex()] == ['lo']
        assert len(Path('/proc/net/route').read_text().splitlines()) == 1
        assert not any(k in os.environ for k in ('DATABASE_URL', 'NEW_ENDPOINT_URL', 'DJANGO_SETTINGS_MODULE'))
        assert connection.settings_dict['HOST'] == '127.0.0.1'
        assert connection.settings_dict['NAME'] == 'phase1f'
        with connection.cursor() as cursor:
            cursor.execute('CREATE SCHEMA kbc_sync')
            for table in ('public.kbc_attendance', 'kbc_sync.kbc_attendance'):
                cursor.execute(f'''CREATE TABLE {table} (
                    "key" text PRIMARY KEY, "ID" text, "date" date, module text,
                    lecture_name text, "Attendance" integer, attendance_status text, "Email" text)''')
            cursor.execute("SELECT count(*) FROM pg_foreign_table")
            assert cursor.fetchone()[0] == 0

    def setUp(self):
        self.old = original_namespace()
        rows = [
            ('a', '301', '2020-10-01', ' M ', ' Lecture 1 ', 1, None, 'old@example.invalid'),
            ('b', '301', '2020-10-08', 'M', 'Session 2', 1, 'absent', 'old@example.invalid'),
            ('c', '301', '2020-10-08', 'M', 'L 3', None, None, 'old@example.invalid'),
            ('d', '302', '2020-11-01', 'Other', '', 0, 'makeup', 'other@example.invalid'),
            ('future', '301', '2999-01-01', 'M', 'Future', 1, None, 'old@example.invalid'),
            ('no-id', None, '2020-10-01', 'M', '', 1, None, None),
        ]
        with connection.cursor() as cursor:
            for table in ('public.kbc_attendance', 'kbc_sync.kbc_attendance'):
                cursor.execute(f'TRUNCATE {table}')
                cursor.executemany(f'INSERT INTO {table} VALUES (%s,%s,%s,%s,%s,%s,%s,%s)', rows)
        self.connect = psycopg.connect  # Already guarded by the isolated runtime.

    @contextmanager
    def direct_transport(self):
        def local_only(dsn, **kwargs):
            self.assertEqual(dsn, 'synthetic-direct')
            self.assertEqual(kwargs['connect_timeout'], 10)
            self.assertNotIn('options', kwargs)
            return self.connect(host='127.0.0.1', port=5432, dbname='phase1f', user='postgres',
                                password='phase1f-synthetic', **kwargs)
        # Resolve Django's local alias before patching the direct transport.
        connections['enrolment'].ensure_connection()
        with patch.object(reads.psycopg, 'connect', side_effect=local_only):
            yield

    def compare(self, name, *args):
        for dsn in ('synthetic-direct', source.NEW_DATABASE):
            with self.subTest(source=dsn), self.direct_transport():
                previous = self.old[name](dsn, *args)
                current = getattr(reads, name)(dsn, *args)
                self.assertEqual(previous, current)
                yield current

    def test_history_identity_email_fallback_unmarked_values_and_day_membership(self):
        for rows in self.compare('read_kbc_attendance_history', '301', 'other@example.invalid'):
            self.assertEqual({r['learnerId'] for r in rows}, {'301'})
            states = {r['recordKey']: r['attendance'] for r in rows}
            self.assertEqual((states['b'], states['c']), ('absent', None))
        for rows in self.compare('read_kbc_attendance_history', '999', 'old@example.invalid'):
            self.assertEqual({r['learnerId'] for r in rows}, {'301'})
        for ids in self.compare('read_kbc_day_learner_ids', date(2020, 10, 8)):
            self.assertEqual(ids, {'301'})

    def test_month_scope_and_recent_date_ranking_match_both_transports(self):
        for rows in self.compare('read_kbc_month_attendance', date(2020, 10, 1), date(2020, 11, 1), ['301']):
            self.assertEqual([r['recordKey'] for r in rows], ['a', 'b', 'c'])
        for recent in self.compare('read_kbc_recent_attendance', 1, ['301']):
            self.assertEqual([r['recordKey'] for r in recent['301']], ['b', 'c'])
        for recent in self.compare('read_kbc_recent_attendance', 4, []):
            self.assertEqual(recent, {})

    def test_direct_month_keeps_timestamp_shaped_legacy_date_compatibility(self):
        with connection.cursor() as cursor:
            cursor.execute('ALTER TABLE public.kbc_attendance ALTER COLUMN "date" TYPE text USING "date"::text')
            cursor.execute('UPDATE public.kbc_attendance SET "date"="date" || %s', [' 00:00:00+00'])
        try:
            with self.direct_transport():
                args = ('synthetic-direct', date(2020, 10, 1), date(2020, 11, 1), ['301'])
                rows = reads.read_kbc_month_attendance(*args)
                self.assertEqual(rows, self.old['read_kbc_month_attendance'](*args))
                self.assertEqual([r['sessionDate'] for r in rows], ['2020-10-01', '2020-10-08', '2020-10-08'])
        finally:
            with connection.cursor() as cursor:
                cursor.execute('ALTER TABLE public.kbc_attendance ALTER COLUMN "date" TYPE date USING substr("date",1,10)::date')

    def test_linked_reader_uses_read_only_transaction_and_local_timeout(self):
        with source.new_database_cursor(read_only=True) as cursor:
            cursor.execute("SELECT current_setting('transaction_read_only'), current_setting('statement_timeout')")
            self.assertEqual(cursor.fetchone(), ('on', '10s'))
