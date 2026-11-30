"""Exercise revision ownership using a fresh, verified local PostgreSQL cluster.

Run: backend/.venv/Scripts/python.exe -B backend/scripts/test_activity_revision_owner_postgres.py
Uses installed PostgreSQL binaries (LMS_TEST_PG_BIN can select their directory).
No Django startup, application settings, live learner data or external services.
"""
import importlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from types import SimpleNamespace
import unittest
import uuid

import psycopg
from psycopg import sql


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
migration = importlib.import_module('learner_api.migrations.0037_activity_revision_owner_integrity')


def run_tests(config, directory):
    class RevisionOwnerTests(unittest.TestCase):
        @classmethod
        def setUpClass(cls):
            cls.db = psycopg.connect(**config, connect_timeout=5)
            cls.addClassCleanup(cls.db.close)
            actual = cls.db.execute('''SELECT host(inet_server_addr()),inet_server_port(),
                current_database(),current_setting('data_directory'),
                current_setting('neon.branch_id',true)''').fetchone()
            if (actual[:3] != (config['host'], config['port'], config['dbname'])
                    or Path(actual[3]).resolve() != directory or actual[4] is not None
                    or not directory.is_relative_to(ROOT / '.qa-tmp')):
                raise RuntimeError('Actual database does not match this disposable local cluster.')
            count = cls.db.execute('''SELECT count(*) FROM information_schema.tables
                WHERE table_schema NOT IN ('pg_catalog','information_schema')''').fetchone()[0]
            cls.db.rollback()
            if count:
                raise RuntimeError('Disposable test database must start empty.')
            cls.editor = SimpleNamespace(connection=SimpleNamespace(vendor='postgresql', cursor=cls.db.cursor))

        def setUp(self):
            self.addCleanup(self.db.rollback)
            self.db.execute('''CREATE SCHEMA "Learner";
                CREATE TABLE "Learner".learners(id bigint PRIMARY KEY);
                INSERT INTO "Learner".learners VALUES (10),(20),(30);
                CREATE TABLE "Learner".learner_progress_entries(
                    id bigint PRIMARY KEY,
                    learner_id bigint NOT NULL REFERENCES "Learner".learners(id) ON DELETE RESTRICT);
                INSERT INTO "Learner".learner_progress_entries VALUES (100,10),(101,10),(200,20);
                CREATE TABLE "Learner".learner_activity_revisions(
                    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    learner_id bigint NOT NULL REFERENCES "Learner".learners(id) ON DELETE CASCADE,
                    progress_id bigint REFERENCES "Learner".learner_progress_entries(id) ON DELETE SET NULL,
                    source_system text NOT NULL,source_ref text NOT NULL,change_kind text NOT NULL,
                    report_month varchar(7),actor text NOT NULL DEFAULT '',
                    before_snapshot jsonb NOT NULL DEFAULT '{}',after_snapshot jsonb NOT NULL DEFAULT '{}',
                    changed_at timestamptz NOT NULL DEFAULT now(),imported_at timestamptz NOT NULL DEFAULT now(),
                    UNIQUE(source_system,source_ref,change_kind));
                INSERT INTO "Learner".learner_activity_revisions
                    (learner_id,progress_id,source_system,source_ref,change_kind,before_snapshot,after_snapshot)
                    VALUES (10,100,'curriculum','first','ksb_mapping_sync','{"ksbs":["K1"]}','{"ksbs":["K2"]}'),
                           (20,200,'curriculum','second','ksb_mapping_sync','{}','{}'),
                           (30,NULL,'legacy','unlinked','timestamp_redistribution','{}','{}');''')

        def install(self):
            migration.install(None, self.editor)

        def revisions(self):
            return self.db.execute(f'SELECT * FROM {migration.REVISIONS} ORDER BY id').fetchall()

        def insert(self, learner=10, progress=100):
            self.db.execute(f'''INSERT INTO {migration.REVISIONS}
                (learner_id,progress_id,source_system,source_ref,change_kind)
                VALUES (%s,%s,'synthetic',%s,'ksb_mapping_sync')''', [learner, progress, uuid.uuid4().hex])

        def rejected(self, operation, constraint=None, error=psycopg.errors.ForeignKeyViolation):
            with self.assertRaises(error) as raised:
                with self.db.transaction():
                    operation()
            if constraint:
                self.assertEqual(raised.exception.diag.constraint_name, constraint)

        def test_old_gap_is_reproduced_then_cross_learner_insert_is_rejected(self):
            # Both original FKs accept this wrong owner. Roll it back before
            # installing the fix, then demonstrate the same write is rejected.
            with self.db.transaction(force_rollback=True):
                self.insert(learner=10, progress=200)
            self.install()
            self.rejected(lambda: self.insert(learner=10, progress=200), migration.OWNER_FK)

        def test_correct_links_and_multiple_revisions_per_activity_are_accepted(self):
            self.install()
            self.insert()
            self.insert()
            self.insert(learner=20, progress=200)
            self.assertEqual(len(self.revisions()), 6)

        def test_revision_owner_cannot_be_changed_to_another_student(self):
            self.install()
            self.rejected(lambda: self.db.execute(f'UPDATE {migration.REVISIONS} SET learner_id=20 WHERE id=1'), migration.OWNER_FK)

        def test_revision_progress_cannot_be_changed_to_another_students_activity(self):
            self.install()
            self.rejected(lambda: self.db.execute(f'UPDATE {migration.REVISIONS} SET progress_id=200 WHERE id=1'), migration.OWNER_FK)
            self.db.execute(f'UPDATE {migration.REVISIONS} SET progress_id=101 WHERE id=1')

        def test_referenced_activity_cannot_change_owner(self):
            self.install()
            self.rejected(lambda: self.db.execute(f'UPDATE {migration.PROGRESS} SET learner_id=20 WHERE id=100'),
                          migration.OWNER_FK, (psycopg.errors.ForeignKeyViolation, psycopg.errors.RestrictViolation))

        def test_deleting_activity_keeps_revision_owner_and_snapshots(self):
            self.install()
            before = self.revisions()
            self.db.execute(f'DELETE FROM {migration.PROGRESS} WHERE id=100')
            after = self.revisions()
            self.assertEqual(after[0], before[0][:2] + (None,) + before[0][3:])
            self.assertEqual(after[1:], before[1:])

        def test_null_progress_remains_optional_but_learner_is_required(self):
            self.install()
            self.insert(learner=30, progress=None)
            self.rejected(lambda: self.insert(learner=999, progress=None))
            self.rejected(lambda: self.insert(learner=None, progress=None), error=psycopg.errors.NotNullViolation)

        def test_unknown_activity_is_rejected(self):
            self.install()
            self.rejected(lambda: self.insert(progress=999))

        def test_original_learner_deletion_behaviour_is_preserved(self):
            self.install()
            self.db.execute('DELETE FROM "Learner".learners WHERE id=30')
            self.assertEqual([row[1] for row in self.revisions()], [10, 20])

        def test_install_and_reinstall_preserve_all_existing_values(self):
            before = self.revisions()
            self.install()
            self.install()
            self.assertEqual(self.revisions(), before)
            self.assertEqual(self.db.execute('''SELECT convalidated FROM pg_constraint
                WHERE conrelid=to_regclass(%s) AND conname=%s''', [migration.REVISIONS, migration.OWNER_FK]).fetchone(), (True,))

        def test_existing_wrong_owner_aborts_migration_without_rewriting_history(self):
            self.insert(learner=10, progress=200)
            before = self.revisions()
            self.rejected(self.install, migration.OWNER_FK)
            self.assertEqual(self.revisions(), before)
            self.assertIsNone(self.db.execute('SELECT to_regclass(%s)', [f'"Learner".{migration.OWNER_KEY}']).fetchone()[0])

        def test_reverse_preserves_history_and_original_foreign_keys(self):
            before = self.revisions()
            self.install()
            migration.uninstall(None, self.editor)
            self.assertEqual(self.revisions(), before)
            self.rejected(lambda: self.insert(progress=999))
            self.db.execute(f'DELETE FROM {migration.PROGRESS} WHERE id=100')
            self.assertEqual(self.revisions()[0][:3], (1, 10, None))
            self.install()

        def test_conflicting_named_constraint_is_not_replaced(self):
            self.db.execute(f'ALTER TABLE {migration.REVISIONS} ADD CONSTRAINT {migration.OWNER_FK} CHECK (true)')
            self.rejected(self.install, error=RuntimeError)
            self.assertEqual(self.db.execute('SELECT contype FROM pg_constraint WHERE conname=%s', [migration.OWNER_FK]).fetchone(), ('c',))

        def test_preinstalled_unvalidated_owner_constraint_gets_validated(self):
            self.db.execute(migration.INDEX_SQL)
            self.db.execute(f'ALTER TABLE {migration.REVISIONS} ADD CONSTRAINT {migration.OWNER_FK} {migration.FK_DEFINITION} NOT VALID')
            self.install()
            self.assertEqual(self.db.execute('SELECT convalidated FROM pg_constraint WHERE conname=%s', [migration.OWNER_FK]).fetchone(), (True,))

        def test_conflicting_owner_index_is_not_replaced(self):
            self.db.execute(f'CREATE INDEX {migration.OWNER_KEY} ON {migration.PROGRESS} (learner_id)')
            self.rejected(self.install, error=RuntimeError)
            self.assertEqual(self.db.execute('''SELECT indisunique FROM pg_index
                WHERE indexrelid=to_regclass(%s)''', [f'"Learner".{migration.OWNER_KEY}']).fetchone(), (False,))

    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(RevisionOwnerTests))
    print(f'COUNTS run={result.testsRun} failures={len(result.failures)} errors={len(result.errors)} skipped={len(result.skipped)}', flush=True)
    return int(not result.wasSuccessful() or bool(result.skipped) or result.testsRun != 15)


def main():
    binaries = Path(os.environ.get('LMS_TEST_PG_BIN') or ROOT / 'enrollment/private/pgsql/bin')
    suffix = '.exe' if os.name == 'nt' else ''
    for name in ('initdb', 'pg_ctl'):
        if not (binaries / (name + suffix)).is_file():
            raise RuntimeError('Installed local PostgreSQL binaries are required; no remote fallback.')
    root = (ROOT / '.qa-tmp' / ('revision-owner-postgres-' + uuid.uuid4().hex[:8])).resolve()
    if not root.is_relative_to(ROOT / '.qa-tmp'):
        raise RuntimeError('Test cluster must remain in this workspace.')
    root.mkdir(parents=True)
    directory = root / 'data'
    password = secrets.token_urlsafe(32)
    password_file = root / 'password.txt'
    password_file.write_text(password, encoding='utf-8')
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]

    def control(name, arguments):
        with (root / (name + '.log')).open('ab') as log:
            result = subprocess.run([str(binaries / (name + suffix)), *arguments],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, timeout=45,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            raise RuntimeError(name + ' failed; inspect the private local test log.')

    started = False
    try:
        control('initdb', ['-D', str(directory), '-U', 'revision_owner_test', '--pwfile', str(password_file),
                           '--auth=scram-sha-256', '--encoding=UTF8', '--locale=C'])
        started = True  # Ensure cleanup also attempts to stop a partial startup.
        control('pg_ctl', ['-D', str(directory), '-l', str(root / 'server.log'), '-w', '-t', '20',
                           '-o', f'-h 127.0.0.1 -p {port}', 'start'])
        config = dict(host='127.0.0.1', port=port, dbname='postgres', user='revision_owner_test', password=password)
        with psycopg.connect(**config, connect_timeout=5, autocommit=True) as db:
            actual = db.execute('''SELECT host(inet_server_addr()),inet_server_port(),
                current_setting('data_directory'),current_setting('neon.branch_id',true)''').fetchone()
            if actual[:2] != ('127.0.0.1', port) or Path(actual[2]).resolve() != directory or actual[3] is not None:
                raise RuntimeError('Local test cluster identity verification failed.')
            name = 'revision_owner_test_' + uuid.uuid4().hex[:8]
            db.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        config['dbname'] = name
        print('Verified fresh local PostgreSQL; synthetic data only, no application startup.', flush=True)
        return run_tests(config, directory)
    finally:
        if started:
            control('pg_ctl', ['-D', str(directory), '-m', 'fast', '-w', '-t', '20', 'stop'])


if __name__ == '__main__':
    raise SystemExit(main())
