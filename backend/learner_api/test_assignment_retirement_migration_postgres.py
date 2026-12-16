"""Real PostgreSQL migration safety tests; invoked only by the verified local harness."""
import importlib
from types import SimpleNamespace
import unittest

migration=importlib.import_module('learner_api.migrations.0048_plan_assignment_retirement')
events=importlib.import_module('coach_api.migrations.0042_activity_plan_database_events')

class RetirementMigrationTests(unittest.TestCase):
    connection=None
    @classmethod
    def setUpClass(cls):
        if (cls.connection is None or cls.connection.info.host != '127.0.0.1'
                or not cls.connection.info.dbname.startswith('test_calendar_retirement_')):
            raise RuntimeError('Use the verified disposable local migration harness.')
    def setUp(self):
        self.db=self.connection
        with self.db.cursor() as c:
            c.execute('CREATE SCHEMA "Learner"')
            c.execute('''CREATE TABLE "Learner".learner_training_plan_modules(id bigint PRIMARY KEY,learner_id bigint NOT NULL,curriculum_module_id text NOT NULL,position int NOT NULL,UNIQUE(learner_id,position))''')
            c.execute('''CREATE TABLE "Learner".history(id bigint PRIMARY KEY,assignment_id bigint REFERENCES "Learner".learner_training_plan_modules(id),payload jsonb NOT NULL)''')
            c.execute('CREATE TABLE "Learner".invalidations(owners bigint[])')
            c.execute('''CREATE FUNCTION "Learner".invalidate_coach_activity(bigint[]) RETURNS void LANGUAGE sql AS 'INSERT INTO "Learner".invalidations VALUES ($1)' ''')
            c.execute(events.definition(6,events.SPECS[6][2],events.SPECS[6][3]))
            for op,refs in [('insert','NEW TABLE AS new_rows'),('update','OLD TABLE AS old_rows NEW TABLE AS new_rows'),('delete','OLD TABLE AS old_rows')]:
                c.execute(f'''CREATE TRIGGER coach_activity_event_6_{op} AFTER {op} ON "Learner".learner_training_plan_modules REFERENCING {refs} FOR EACH STATEMENT EXECUTE FUNCTION "Learner".coach_activity_event_6()''')
            c.execute('''INSERT INTO "Learner".learner_training_plan_modules VALUES (1,10,'A',1),(2,20,'B',1)''')
            c.execute('''INSERT INTO "Learner".history VALUES (1,1,'{"progress":17,"attendance":"present","link":"https://example.test/teams"}'),(2,2,'{"submission":8}')''')
            c.execute('DELETE FROM "Learner".invalidations')
    def tearDown(self):
        self.db.rollback()
    def apply(self):
        migration.forward(None,SimpleNamespace(connection=SimpleNamespace(vendor='postgresql',cursor=self.db.cursor)))
    def fingerprint(self):
        return self.db.execute('SELECT jsonb_agg(to_jsonb(h) ORDER BY id) FROM "Learner".history h').fetchone()[0]
    def test_new_column_preserves_all_rows_and_history(self):
        before=self.fingerprint();self.apply()
        self.assertEqual(self.db.execute('SELECT id,retired_at FROM "Learner".learner_training_plan_modules ORDER BY id').fetchall(),[(1,None),(2,None)])
        self.assertEqual(self.fingerprint(),before)
    def test_repeat_application_preserves_retirement_and_notifies_only_owner(self):
        self.apply();before=self.fingerprint()
        self.db.execute('UPDATE "Learner".learner_training_plan_modules SET retired_at=now() WHERE id=1')
        retired=self.db.execute('SELECT retired_at FROM "Learner".learner_training_plan_modules WHERE id=1').fetchone()[0]
        self.assertEqual(self.db.execute('SELECT owners FROM "Learner".invalidations').fetchall(),[([10],)])
        self.apply()
        self.assertEqual(self.db.execute('SELECT retired_at FROM "Learner".learner_training_plan_modules WHERE id=1').fetchone()[0],retired)
        self.assertEqual(self.fingerprint(),before)
        self.assertIsNone(self.db.execute('SELECT retired_at FROM "Learner".learner_training_plan_modules WHERE id=2').fetchone()[0])
    def test_wrong_column_fails_without_overwriting(self):
        self.db.execute('ALTER TABLE "Learner".learner_training_plan_modules ADD COLUMN retired_at text')
        self.db.execute("UPDATE \"Learner\".learner_training_plan_modules SET retired_at='preserve'")
        with self.assertRaisesRegex(RuntimeError,'nullable timestamptz'):self.apply()
        self.assertEqual(self.db.execute('SELECT retired_at FROM "Learner".learner_training_plan_modules ORDER BY id').fetchall(),[('preserve',),('preserve',)])
    def test_missing_trigger_fails(self):
        self.db.execute('DROP TRIGGER coach_activity_event_6_update ON "Learner".learner_training_plan_modules')
        with self.assertRaisesRegex(RuntimeError,'enabled canonical activity triggers'):self.apply()
    def test_transaction_rollback_restores_schema_and_history(self):
        before=self.fingerprint()
        body=self.db.execute('SELECT prosrc FROM pg_proc WHERE oid=\'"Learner".coach_activity_event_6()\'::regprocedure').fetchone()[0]
        self.db.execute('SAVEPOINT rehearsal');self.apply()
        self.db.execute('UPDATE "Learner".learner_training_plan_modules SET retired_at=now() WHERE id=1')
        self.db.execute('ROLLBACK TO SAVEPOINT rehearsal')
        self.assertEqual(self.fingerprint(),before)
        self.assertEqual(self.db.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema='Learner' AND table_name='learner_training_plan_modules' AND column_name='retired_at'").fetchone()[0],0)
        self.assertEqual(self.db.execute('SELECT prosrc FROM pg_proc WHERE oid=\'"Learner".coach_activity_event_6()\'::regprocedure').fetchone()[0],body)
        self.assertEqual(self.db.execute('SELECT count(*) FROM "Learner".invalidations').fetchone()[0],0)
    def test_no_destructive_automatic_reverse(self):
        from django.db.migrations.exceptions import IrreversibleError
        from django.db.migrations.state import ProjectState
        self.assertFalse(migration.Migration.operations[0].reversible)
        with self.assertRaises(IrreversibleError):
            migration.Migration('0048_plan_assignment_retirement', 'learner_api').unapply(ProjectState(), None)
        self.assertIn(('learner_api','0047_chart_index_recovery_boundary'),migration.Migration.dependencies)
        self.assertIn(('coach_api','0042_activity_plan_database_events'),migration.Migration.dependencies)
