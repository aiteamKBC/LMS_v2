"""Exercise existing-schema ownership in a new loopback-only PostgreSQL container.

No application settings, environment files, migrations or shared DB are used.
Only the already existing timing-draft table shape is reproduced as a fixture.
Requires the installed postgres:16 image; never downloads packages or images.
"""
import json
import socket
import subprocess
import sys
import time
import unittest
import uuid
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from learner_api import timing_ownership as ownership

START = datetime(2026, 12, 14, 10, tzinfo=timezone.utc)


def context(session='session-a', learner='synthetic-1', page=False, kind='commercial'):
    return dict(kind=kind, learner_id=learner, session_id=session,
                token_hash='synthetic-token-' + session, page=page)


def concurrent_observe(config, session, barrier_at, intervals):
    with psycopg.connect(**config) as connection:
        while time.monotonic() < barrier_at:
            time.sleep(.005)
        with connection.cursor() as cursor:
            return ownership.observe(cursor, **context(session), started_at=START,
                now=START + timedelta(seconds=30), intervals=intervals)


def run(config):
    class OwnershipTests(unittest.TestCase):
        def setUp(self):
            self.db = psycopg.connect(**config, autocommit=True)
            self.addCleanup(self.db.close)
            self.db.execute('TRUNCATE learner_activity_timing_drafts')

        def reserve(self, session='session-a', at=0, active=True, page=False, learner='synthetic-1'):
            with self.db.transaction(), self.db.cursor() as cursor:
                ownership.reserve(cursor, **context(session, learner, page), now=START + timedelta(seconds=at), active=active)

        def observe(self, intervals, session='session-a', now=30, page=False, learner='synthetic-1'):
            with self.db.transaction(), self.db.cursor() as cursor:
                return ownership.observe(cursor, **context(session, learner, page), started_at=START,
                    now=START + timedelta(seconds=now), intervals=intervals)

        def total(self, session='session-a', page=False, learner='synthetic-1'):
            with self.db.transaction(), self.db.cursor() as cursor:
                spans = ownership.verified_intervals(cursor, **context(session, learner, page),
                    started_at=START, now=START + timedelta(days=2))
            return sum(b-a for a,b in spans) / 1000

        def test_sequential_visits_accumulate_fifteen_seconds(self):
            self.reserve()
            self.observe([[0, 10000]])
            self.reserve('session-b', at=10)
            self.observe([[10000, 15000]], 'session-b')
            self.assertEqual(self.total() + self.total('session-b'), 15)

        def test_fully_overlapping_devices_credit_at_most_twenty(self):
            self.reserve(); self.reserve('session-b')
            self.observe([[0, 20000]])
            self.observe([[0, 20000]], 'session-b')
            self.assertEqual(self.total() + self.total('session-b'), 20)

        def test_apprenticeship_uses_same_exclusion(self):
            granted = []
            with self.db.transaction(), self.db.cursor() as cursor:
                for session in ('session-a', 'session-b'):
                    identity = context(session, kind='apprenticeship')
                    ownership.reserve(cursor, **identity, now=START)
                    ownership.observe(cursor, **identity, started_at=START,
                        now=START+timedelta(seconds=20), intervals=[[0,20000]])
                    granted.extend(ownership.verified_intervals(cursor, **identity,
                        started_at=START, now=START+timedelta(seconds=20)))
            self.assertEqual(sum(b-a for a,b in granted), 20000)

        def test_programme_type_route_cannot_split_one_learner_ownership(self):
            with self.db.transaction(), self.db.cursor() as cursor:
                grants = []
                for session, kind in (('commercial-session', 'commercial'), ('apprenticeship-session', 'apprenticeship')):
                    scope = context(session, kind=kind)
                    ownership.reserve(cursor, **scope, now=START)
                    grants.extend(ownership.observe(cursor, **scope, started_at=START,
                        now=START+timedelta(seconds=20), intervals=[[0,20000]]))
            self.assertEqual(sum(b-a for a,b in grants), 20000)

        def test_partial_overlap_retains_all_nonoverlapping_time(self):
            self.reserve(); self.reserve('session-b')
            self.observe([[0, 20000]])
            self.observe([[10000, 30000]], 'session-b')
            self.assertEqual(self.total(), 20)
            self.assertEqual(self.total('session-b'), 10)

        def test_concurrent_backend_processes_cannot_double_credit(self):
            self.reserve(); self.reserve('session-b')
            with ProcessPoolExecutor(max_workers=2) as pool:
                at = time.monotonic() + 2
                jobs = [pool.submit(concurrent_observe, config, session, at, [[0, 20000]])
                        for session in ('session-a', 'session-b')]
                [job.result(timeout=30) for job in jobs]
            self.assertEqual(self.total() + self.total('session-b'), 20)

        def test_concurrent_retry_of_same_session_is_idempotent(self):
            self.reserve()
            with ProcessPoolExecutor(max_workers=2) as pool:
                at = time.monotonic() + 2
                jobs = [pool.submit(concurrent_observe, config, 'session-a', at, [[0, 20000]]) for _ in range(2)]
                receipts = [job.result(timeout=30) for job in jobs]
            self.assertEqual(receipts[0], receipts[1])
            self.assertEqual(self.total(), 20)

        def test_page_loses_priority_when_an_activity_starts(self):
            self.reserve('page', page=True)
            self.observe([[0, 10000]], 'page', now=10, page=True)
            self.reserve('session-a', at=10)
            self.observe([[10000, 20000]], 'page', page=True)
            self.observe([[10000, 20000]])
            self.assertEqual(self.total('page', page=True), 10)
            self.assertEqual(self.total(), 10)

        def test_page_resumes_after_other_activity_releases(self):
            self.reserve('page', page=True); self.reserve()
            self.reserve(at=10, active=False)
            self.observe([[0, 20000]], 'page', page=True)
            self.assertEqual(self.total('page', page=True), 10)

        def test_expired_session_gap_cannot_be_backfilled_on_recovery(self):
            self.reserve()
            self.observe([[0, 20000]])
            self.reserve(at=200)
            self.observe([[0, 210000]], now=210)
            self.assertEqual(self.total(), 100)  # 0..90 and 200..210 only.

        def test_different_learners_do_not_block_each_other(self):
            self.reserve(); self.reserve('session-b', learner='synthetic-2')
            self.observe([[0, 20000]])
            self.observe([[0, 20000]], 'session-b', learner='synthetic-2')
            self.assertEqual(self.total(), 20)
            self.assertEqual(self.total('session-b', learner='synthetic-2'), 20)

        def test_failed_transaction_rolls_back_claim(self):
            self.reserve(); self.reserve('session-b')
            with self.assertRaises(RuntimeError), self.db.transaction(), self.db.cursor() as cursor:
                ownership.observe(cursor, **context(), started_at=START, now=START+timedelta(seconds=20), intervals=[[0,20000]])
                raise RuntimeError('synthetic rollback')
            self.observe([[0,20000]], 'session-b')
            self.assertEqual(self.total(), 0)
            self.assertEqual(self.total('session-b'), 20)

        def test_signed_identity_mismatch_and_future_intervals_are_rejected(self):
            self.reserve()
            with self.assertRaises(ownership.OwnershipError), self.db.transaction(), self.db.cursor() as cursor:
                ownership.observe(cursor, **{**context(), 'token_hash': 'wrong'}, started_at=START,
                                  now=START+timedelta(seconds=20), intervals=[[0,20000]])
            for spans in ([[0, 31000]], [[True, 1000]], [[1000, 0]], [[-1, 1000]]):
                with self.assertRaises(ownership.OwnershipError):
                    self.observe(spans)
            self.assertEqual(self.total(), 0)

        def test_existing_ordinary_draft_is_not_reinterpreted_or_modified(self):
            self.db.execute('INSERT INTO learner_activity_timing_drafts VALUES(%s,%s,%s,%s,12,%s)',
                            ['ordinary-signed-id', 'old-hash', START, json.dumps([[0,86400000]]), START])
            self.reserve(); self.observe([[0,20000]])
            row = self.db.execute("SELECT token_hash,windows,elapsed_seconds FROM learner_activity_timing_drafts WHERE session_id='ordinary-signed-id'").fetchone()
            self.assertEqual(row, ('old-hash', [[0,86400000]], 12))

        def test_autocommit_cannot_release_lock_before_writes(self):
            with self.db.cursor() as cursor, self.assertRaisesRegex(ownership.OwnershipError, 'requires a transaction'):
                ownership.reserve(cursor, **context(), now=START)
            self.assertEqual(self.db.execute('SELECT count(*) FROM learner_activity_timing_drafts').fetchone()[0], 0)

        def test_stale_transaction_snapshot_is_rejected(self):
            with self.db.transaction(), self.db.cursor() as cursor:
                cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
                with self.assertRaisesRegex(ownership.OwnershipError, 'READ COMMITTED'):
                    ownership.reserve(cursor, **context(), now=START)

        def test_day_boundary_retains_nonoverlap_without_duplicate_credit(self):
            # Evidence is partitioned by UTC day; midnight must not reset the
            # learner-wide exclusion or lose a segment spanning both rows.
            midnight = START.replace(hour=23, minute=59, second=50)
            with self.db.transaction(), self.db.cursor() as cursor:
                for session in ('session-a', 'session-b'):
                    ownership.reserve(cursor, **context(session), now=midnight)
                    ownership.observe(cursor, **context(session), started_at=midnight,
                        now=midnight+timedelta(seconds=20), intervals=[[0,20000]])
            self.assertEqual(self.total() + self.total('session-b'), 20)

        def test_missing_online_reservation_does_not_invent_old_time(self):
            self.assertEqual(self.observe([[0,20000]]), [])
            self.assertEqual(self.total(), 0)

        def test_overlapping_request_order_does_not_change_combined_credit(self):
            self.reserve(); self.reserve('session-b')
            self.observe([[10000,30000]], 'session-b')
            self.observe([[0,20000]])
            self.assertEqual(self.total() + self.total('session-b'), 30)
            self.observe([[0,20000]])
            self.observe([[10000,30000]], 'session-b')
            self.assertEqual(self.total() + self.total('session-b'), 30)

    return unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(OwnershipTests)).wasSuccessful()


def main():
    subprocess.run(['docker', 'image', 'inspect', 'postgres:16'], check=True, capture_output=True)
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0)); port = listener.getsockname()[1]
    name = 'lms-timing-isolated-' + uuid.uuid4().hex[:12]
    started = False
    try:
        subprocess.run(['docker', 'run', '--detach', '--rm', '--pull=never', '--name', name,
                        '--publish', f'127.0.0.1:{port}:5432', '--env', 'POSTGRES_HOST_AUTH_METHOD=trust',
                        'postgres:16'], check=True, capture_output=True)
        started = True
        assert subprocess.check_output(['docker', 'port', name, '5432/tcp'], text=True).strip() == f'127.0.0.1:{port}'
        config = dict(host='127.0.0.1', port=port, dbname='postgres', user='postgres', connect_timeout=3)
        deadline = time.monotonic()+30
        while True:
            try:
                with psycopg.connect(**config, autocommit=True) as db:
                    assert not db.execute("SELECT current_setting('neon.branch_id',true)").fetchone()[0]
                    assert db.execute("SELECT count(*) FROM pg_tables WHERE schemaname NOT IN ('pg_catalog','information_schema')").fetchone()[0] == 0
                    db.execute('''CREATE TABLE learner_activity_timing_drafts (
                        session_id varchar(64) PRIMARY KEY, token_hash varchar(64) NOT NULL,
                        started_at timestamptz NOT NULL, windows jsonb NOT NULL,
                        elapsed_seconds integer NOT NULL CHECK(elapsed_seconds>=0), updated_at timestamptz NOT NULL)''')
                break
            except psycopg.OperationalError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.25)
        core_passed = run(config)
        from owned_timing_integration import run as integration
        integrated = integration(config)
        return 0 if core_passed and integrated else 1
    finally:
        if started:
            subprocess.run(['docker', 'stop', '--time', '5', name], check=True, capture_output=True)
        print('Disposable PostgreSQL stopped; no application DB or migrations used.')


if __name__ == '__main__':
    raise SystemExit(main())
