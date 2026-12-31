"""Commit/rollback write-barrier regressions on a verified disposable cluster."""
import unittest
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row
import ksb45_dev_correction as correction
import test_source_activity_ksbs_postgres as isolated


def run(config):
    def local():
        db=psycopg.connect(**config,row_factory=dict_row)
        actual=db.execute("SELECT host(inet_server_addr()) host,inet_server_port() port,current_setting('neon.branch_id',true) branch").fetchone()
        assert actual=={'host':'127.0.0.1','port':config['port'],'branch':None}
        db.rollback()
        return db

    class WindowTests(unittest.TestCase):
        def setUp(self):
            with local() as db:
                db.execute('CREATE TABLE IF NOT EXISTS public.window_probe(id int PRIMARY KEY,value int)')
                db.execute('INSERT INTO public.window_probe VALUES(1,0) ON CONFLICT(id) DO UPDATE SET value=0')

        def check_handoff(self,commit):
            barrier=correction.VerificationBarrier(['public.window_probe'])
            try:
                with local() as writer:
                    writer.execute('LOCK TABLE public.window_probe IN SHARE ROW EXCLUSIVE MODE')
                    writer.execute('UPDATE public.window_probe SET value=7 WHERE id=1')
                    with patch.object(correction,'connect',side_effect=local):
                        barrier.queue(writer)
                        writer.commit() if commit else writer.rollback()
                        barrier.wait()
                    with local() as independent:
                        self.assertEqual(independent.execute('SELECT value FROM public.window_probe').fetchone()['value'],7 if commit else 0)
                    with local() as competing:
                        competing.execute("SET LOCAL lock_timeout='250ms'")
                        with self.assertRaises(psycopg.errors.LockNotAvailable):
                            competing.execute('UPDATE public.window_probe SET value=9')
                        competing.rollback()
            finally:
                barrier.close()
            with local() as db:
                db.execute("SET LOCAL lock_timeout='250ms'")
                self.assertEqual(db.execute('UPDATE public.window_probe SET value=11 RETURNING value').fetchone()['value'],11)

        def test_commit_handoff_blocks_competing_writes_but_allows_independent_reads(self):
            self.check_handoff(True)

        def test_rollback_handoff_preserves_original_and_releases_window(self):
            self.check_handoff(False)

        def test_exception_after_queue_releases_barrier_after_rollback(self):
            barrier=correction.VerificationBarrier(['public.window_probe'])
            try:
                with self.assertRaisesRegex(RuntimeError,'simulated precommit failure'):
                    with local() as db,patch.object(correction,'connect',side_effect=local):
                        db.execute('LOCK TABLE public.window_probe IN SHARE ROW EXCLUSIVE MODE')
                        db.execute('UPDATE public.window_probe SET value=7')
                        barrier.queue(db)
                        raise RuntimeError('simulated precommit failure')
                barrier.wait()
            finally:
                barrier.close()
            with local() as db:
                self.assertEqual(db.execute('SELECT value FROM public.window_probe').fetchone()['value'],0)
                db.execute("SET LOCAL lock_timeout='250ms'")
                db.execute('UPDATE public.window_probe SET value=1')

        def test_rehearsal_savepoint_keeps_window_during_independent_rollback_read(self):
            with local() as writer:
                writer.execute('LOCK TABLE public.window_probe IN SHARE ROW EXCLUSIVE MODE NOWAIT')
                writer.execute('SAVEPOINT rehearsal')
                writer.execute('UPDATE public.window_probe SET value=7')
                writer.execute('ROLLBACK TO SAVEPOINT rehearsal')
                writer.execute('RELEASE SAVEPOINT rehearsal')
                with local() as independent:
                    self.assertEqual(independent.execute('SELECT value FROM public.window_probe').fetchone()['value'],0)
                with local() as competing:
                    with self.assertRaises(psycopg.errors.LockNotAvailable):
                        competing.execute('LOCK TABLE public.window_probe IN ROW EXCLUSIVE MODE NOWAIT')
                    competing.rollback()
                writer.execute('UPDATE public.window_probe SET value=8')
            with local() as independent:
                self.assertEqual(independent.execute('SELECT value FROM public.window_probe').fetchone()['value'],8)

    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(WindowTests))
    return result.wasSuccessful() and result.testsRun==4 and not result.skipped


if __name__=='__main__':
    isolated.run=run
    raise SystemExit(isolated.main())
