"""Programme-bound signoffs on the verified disposable PostgreSQL contract."""
import importlib
from types import SimpleNamespace

import psycopg

from .test_monthly_log_status_postgres import MonthlyLogStatusPostgresTests, MonthlyLogApplicationWriterTests
from .monthly_programme_scope import signature_programme_key, signature_scope_sql

migration = importlib.import_module('learner_api.migrations.0040_monthly_signature_programme_scope')


class MonthlyProgrammeScopePostgresTests(MonthlyLogStatusPostgresTests):
    """Also rerun the existing status, locking, race and ownership cases."""

    def setUp(self):
        super().setUp()
        connection = SimpleNamespace(vendor='postgresql',cursor=self.db.cursor)
        with self.db.transaction():
            migration.install(None,SimpleNamespace(connection=connection))

    def choose(self, programme):
        self.db.execute('UPDATE "Learner".learners SET programme_id=%s WHERE id=70',[str(programme)])

    def test_second_programme_target_is_rejected_before_ambiguity(self):
        # The authorized change permits a second programme, preserving the
        # original link instead of applying a signoff to both programmes.
        first=self.target(programme=10);signature,linked=self.sign('learner')
        self.assertEqual(linked,first)
        second=self.target(programme=11)
        self.assertEqual(self.db.execute('SELECT monthly_target_id FROM "Learner".learner_monthly_signatures WHERE id=%s',[signature]).fetchone(),(first,))
        self.assertEqual(self.db.execute('SELECT month_status FROM "Learner".learner_monthly_targets WHERE id=%s',[second]).fetchone(),('open',))

    def scoped_sign(self, role, programme, **kwargs):
        key=signature_programme_key({'programme_id':str(programme)},7)
        return self.sign(role,programme=key,**kwargs)

    def visible(self):
        return self.db.execute(f'''SELECT s.id FROM "Learner".learner_monthly_signatures s
            WHERE s.learner_id=70 AND {signature_scope_sql()} ORDER BY s.id''').fetchall()

    def test_retains_locked_previous_programme_and_signs_only_current_target(self):
        old=self.target(programme=10)
        self.scoped_sign('learner',10);self.scoped_sign('coach',10)
        before=self.db.execute('SELECT to_jsonb(s) FROM "Learner".learner_monthly_signatures s ORDER BY id').fetchall()
        self.choose(20);new=self.target(programme=20)
        self.assertEqual(self.db.execute('SELECT to_jsonb(s) FROM "Learner".learner_monthly_signatures s ORDER BY id').fetchall(),before)
        self.assertEqual(self.visible(),[])
        current=self.scoped_sign('learner',20)
        self.assertEqual(current[1],new)
        self.assertEqual(self.visible(),[(current[0],)])
        self.assertEqual(self.db.execute('SELECT id,month_status FROM "Learner".learner_monthly_targets ORDER BY id').fetchall(),[(old,'locked'),(new,'partially_signed')])

    def test_late_target_links_scoped_signature_without_touching_other_programme(self):
        old=self.target(programme=10);self.choose(20)
        sign=self.scoped_sign('learner',20)
        self.assertIsNone(sign[1])
        target=self.target(programme=20)
        self.assertEqual(self.db.execute('SELECT monthly_target_id FROM "Learner".learner_monthly_signatures WHERE id=%s',[sign[0]]).fetchone(),(target,))
        self.assertEqual(self.db.execute('SELECT month_status FROM "Learner".learner_monthly_targets WHERE id=%s',[old]).fetchone(),('open',))

    def test_ambiguous_unlinked_legacy_signature_is_preserved_for_review(self):
        self.choose(20)
        sign=self.sign('learner',programme='lms:7')
        self.target(programme=10)
        before=self.db.execute('SELECT to_jsonb(s) FROM "Learner".learner_monthly_signatures s WHERE id=%s',[sign[0]]).fetchone()
        self.target(programme=20)
        self.assertEqual(self.db.execute('SELECT to_jsonb(s) FROM "Learner".learner_monthly_signatures s WHERE id=%s',[sign[0]]).fetchone(),before)
        self.assertEqual(self.visible(),[])
        with self.assertRaises(psycopg.errors.RaiseException):
            self.sign('coach',programme='lms:7')

    def test_targetless_scoped_signature_does_not_match_another_programme(self):
        sign=self.scoped_sign('learner',10)
        self.assertEqual(self.visible(),[(sign[0],)])
        self.choose(20)
        self.assertEqual(self.visible(),[])

    def test_existing_link_cannot_be_moved_by_changing_programme_key(self):
        self.target(programme=10);signature=self.scoped_sign('learner',10)
        self.target(programme=20)
        with self.assertRaises(psycopg.errors.RaiseException):
            self.db.execute('UPDATE "Learner".learner_monthly_signatures SET programme_key=%s WHERE id=%s',
                            ['lms:7:programme:20',signature[0]])

    def test_wrong_owner_key_and_target_are_rejected(self):
        old=self.target(programme=10);self.target(programme=20)
        with self.assertRaises(psycopg.errors.RaiseException):
            self.sign('learner',programme='lms:8:programme:10')
        with self.assertRaises(psycopg.errors.RaiseException):
            self.db.execute('''INSERT INTO "Learner".learner_monthly_signatures
                (learner_id,report_month,signer_role,source_system,source_ref,programme_key,source_learner_id,monthly_target_id)
                VALUES (70,'2026-10','learner','lms','lms-monthly:wrong-target','lms:7:programme:20','7001',%s)''',[old])

    def test_exact_programme_target_takes_precedence_over_generic(self):
        self.db.execute('''INSERT INTO "Learner".learner_monthly_targets
            (learner_id,report_month,target_hours,source_system) VALUES (70,'2026-10',20,'test')''')
        exact=self.target(programme=10)
        self.assertEqual(self.scoped_sign('learner',10)[1],exact)

    def test_idempotent_install_preserves_signatures(self):
        target=self.target();signature=self.scoped_sign('learner',10)
        with self.db.transaction():
            migration.install(None,SimpleNamespace(connection=SimpleNamespace(vendor='postgresql',cursor=self.db.cursor)))
        self.assertEqual(self.db.execute('SELECT monthly_target_id FROM "Learner".learner_monthly_signatures WHERE id=%s',[signature[0]]).fetchone(),(target,))


class MonthlyProgrammeApplicationWriterTests(MonthlyLogApplicationWriterTests):
    def setUp(self):
        super().setUp()
        with self.db.transaction():
            migration.install(None,SimpleNamespace(connection=SimpleNamespace(vendor='postgresql',cursor=self.db.cursor)))
