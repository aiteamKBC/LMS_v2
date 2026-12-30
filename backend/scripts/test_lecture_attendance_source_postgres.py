"""Canonical lecture source regressions in a fresh disposable local cluster."""
import importlib
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import test_source_activity_ksbs_postgres as isolated


def run(config):
    from django.apps import AppConfig
    from django.conf import settings
    backend = Path(__file__).resolve().parents[1]
    names = [p.parent.name for p in backend.glob('*/models.py')]
    database = {'ENGINE': 'django.db.backends.postgresql', 'HOST': '127.0.0.1',
                'PORT': config['port'], 'NAME': 'postgres', 'USER': 'postgres', 'PASSWORD': ''}
    settings.configure(SECRET_KEY='synthetic-lecture-source', USE_TZ=True,
        DATABASES={alias: dict(database) for alias in ('default', 'enrolment')},
        INSTALLED_APPS=['django.contrib.auth', 'django.contrib.contenttypes',
                        *[AppConfig(n, importlib.import_module(n)) for n in names]])
    import django
    django.setup()
    from learner_api.lecture_attendance_source import historical_rows

    with psycopg.connect(**config, autocommit=True) as db:
        assert db.execute("SELECT current_setting('neon.branch_id',true)").fetchone()[0] is None
        db.execute('''CREATE SCHEMA "Learner";
            CREATE TABLE "Learner".learners(id bigint PRIMARY KEY,enrolment_id bigint,aptem_id bigint);
            CREATE TABLE "Learner".source_lms_attendance(source_key text,learner_id bigint,aptem_id bigint,
                attendance_date date,attendance_value integer,attendance_status text,module text,
                lecture_name text,source_created_at timestamptz);
            INSERT INTO "Learner".learners VALUES(1,11,111),(2,22,222);
            INSERT INTO "Learner".source_lms_attendance VALUES
                ('present',1,111,'2026-01-01',1,'present','Module','Lecture 1',NULL),
                ('late',1,111,'2026-01-02',1,'late','Module','Lecture 2',NULL),
                ('absent',1,111,'2026-01-03',0,'absent','Module','Lecture 3',NULL),
                ('invalid-value',1,111,'2026-01-04',2,'unknown','Module','Unknown',NULL),
                ('undated',1,111,NULL,1,'present','Module','Undated',NULL),
                ('other-owner',2,222,'2026-01-01',1,'present','Other','Other',NULL),
                ('wrong-aptem',1,222,'2026-01-01',1,'present','Other','Other',NULL),
                ('wrong-profile',2,111,'2026-01-01',1,'present','Other','Other',NULL)''')
        def fingerprint():
            return db.execute('SELECT md5(string_agg(to_jsonb(a)::text,\'\' ORDER BY source_key)) FROM "Learner".source_lms_attendance a').fetchone()[0]
        before = fingerprint()

        class CanonicalSourceTests(unittest.TestCase):
            def learner(self, **changes):
                return SimpleNamespace(**dict(dict(id=11, aptem_id=111, username='Synthetic',
                                                  email='shared@example.test'), **changes))

            def test_real_canonical_sql_without_legacy_public_table(self):
                self.assertIsNone(db.execute("SELECT to_regclass('public.kbc_attendance')").fetchone()[0])
                rows = historical_rows(self.learner())
                self.assertEqual([r['session_id'] for r in rows], ['absent', 'late', 'present'])
                self.assertEqual([r['attendance_status'] for r in rows], ['absent', 'late', 'present'])
                self.assertTrue(all(r['learner_id'] == 11 and r['source'] == 'kbc-attendance' for r in rows))

            def test_cross_profile_aptem_and_enrolment_do_not_leak(self):
                self.assertEqual(historical_rows(self.learner(aptem_id=222)), [])
                self.assertEqual(historical_rows(self.learner(id=1)), [])
                self.assertEqual([r['session_id'] for r in historical_rows(self.learner(id=22, aptem_id=222))], ['other-owner'])

            def test_missing_identity_is_empty_without_email_matching(self):
                self.assertEqual(historical_rows(self.learner(aptem_id=None)), [])

            def test_reads_work_in_database_enforced_read_only_transaction(self):
                from django.db import connections, transaction
                with transaction.atomic(using='enrolment'):
                    with connections['enrolment'].cursor() as cursor:
                        cursor.execute('SET TRANSACTION READ ONLY')
                    self.assertEqual(len(historical_rows(self.learner())), 3)

        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(CanonicalSourceTests))
        assert fingerprint() == before, 'Attendance rows changed during read validation'
    from django.db import connections
    connections.close_all()
    return result.wasSuccessful()


if __name__ == '__main__':
    isolated.run = run
    raise SystemExit(isolated.main())
