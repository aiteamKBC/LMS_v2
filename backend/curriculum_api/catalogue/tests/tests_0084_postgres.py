"""Real isolated PostgreSQL compatibility/recovery cases; use guarded runner."""
from importlib import import_module
import unittest

from django.db import connection, transaction, IntegrityError
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.state import ProjectState

M = import_module('curriculum_api.migrations.0084_free_course_authoring_prerequisites')


def query(sql, params=()):
    with connection.cursor() as cur:
        cur.execute(sql,params)
        return cur.fetchall() if cur.description else []


def install():
    with connection.schema_editor() as editor:
        M.install(None,editor)


class PrerequisiteMigrationTests(unittest.TestCase):
    def setUp(self):
        self.atomic=transaction.atomic()
        self.atomic.__enter__()
        self.addCleanup(self.rollback)
        query('''CREATE SCHEMA curriculum; CREATE SCHEMA enrolment;
          CREATE TABLE enrolment."Staff_users"(id bigint PRIMARY KEY,"Access_extra" varchar);
          CREATE TABLE curriculum.free_courses(id varchar(128) PRIMARY KEY,display_order integer NOT NULL);
          CREATE TABLE curriculum.free_course_weeks(id varchar(128) PRIMARY KEY,course_id varchar(128),display_order integer NOT NULL,deleted_at timestamptz);
          CREATE TABLE curriculum.free_programme_components(id varchar(128) PRIMARY KEY,free_module_id varchar(128),display_order integer NOT NULL,deleted_at timestamptz,settings_json jsonb);
          CREATE TABLE curriculum.quizzes(id bigint PRIMARY KEY,programme_id varchar,week_id varchar);
          CREATE TABLE curriculum.quiz_course_links(id bigint PRIMARY KEY,quiz_id bigint,module_catalogue_id varchar,week_id varchar);
          CREATE TABLE curriculum.quiz_component_links(quiz_id bigint,component_id varchar);
          INSERT INTO enrolment."Staff_users" VALUES(1,'curriculum');
          INSERT INTO curriculum.free_courses VALUES('course',0);
          INSERT INTO curriculum.free_course_weeks VALUES('week','course',0,NULL);
          INSERT INTO curriculum.quizzes VALUES(2517,'retained','old-week'),(4388,'PROG-ME-L4','kept');
          INSERT INTO curriculum.free_programme_components VALUES
          ('video25a','week',1,'2026-01-01','{"linkedQuizId":"2517"}'),
          ('p4aud','week',1,NULL,'{"linkedQuizId":"4388"}'),
          ('video25b','week',24,'2026-01-01','{}'),
          ('video26','week',24,'2026-01-01','{}');
          INSERT INTO curriculum.quiz_component_links VALUES(2517,'video25a'),(4388,'p4aud');''')

    def rollback(self):
        transaction.set_rollback(True)
        self.atomic.__exit__(None,None,None)

    def preserved_rows(self):
        # Explicit old columns: generated column creation must not mask changes.
        return {
          'components':query('SELECT id,free_module_id,display_order,deleted_at,settings_json FROM curriculum.free_programme_components ORDER BY id'),
          'weeks':query('SELECT id,course_id,display_order,deleted_at FROM curriculum.free_course_weeks ORDER BY id'),
          'quizzes':query('SELECT id,programme_id,week_id FROM curriculum.quizzes ORDER BY id'),
          'links':query('SELECT * FROM curriculum.quiz_component_links ORDER BY quiz_id'),
          'course_links':query('SELECT id,quiz_id,module_catalogue_id,week_id FROM curriculum.quiz_course_links ORDER BY id'),
          'staff':query('SELECT * FROM enrolment."Staff_users" ORDER BY id')}

    def test_fresh_prerequisite_install_preserves_all_historical_rows(self):
        before=self.preserved_rows()
        install()
        self.assertEqual(before,self.preserved_rows())
        self.assertEqual(query('SELECT id,active_display_order FROM curriculum.free_programme_components ORDER BY id'),
            [('p4aud',1),('video25a',None),('video25b',None),('video26',None)])
        query('INSERT INTO enrolment."Staff_users" VALUES(2,%s)', ['support,free-course-authoring'])
        with self.assertRaises(IntegrityError),transaction.atomic():
            query('INSERT INTO enrolment."Staff_users" VALUES(3,%s)',['unexpected-grant'])
        self.assertEqual(query("SELECT to_regclass('curriculum.free_course_authoring_idempotency') IS NOT NULL"),[(True,)])

    def test_exact_existing_objects_are_adopted_without_recreation(self):
        install()
        before=query("SELECT oid,conname FROM pg_constraint WHERE connamespace='curriculum'::regnamespace ORDER BY oid")
        indexes=query("SELECT oid,relname FROM pg_class WHERE relnamespace='curriculum'::regnamespace AND relkind IN ('i','S') ORDER BY oid")
        rows=self.preserved_rows()
        install()
        self.assertEqual(before,query("SELECT oid,conname FROM pg_constraint WHERE connamespace='curriculum'::regnamespace ORDER BY oid"))
        self.assertEqual(indexes,query("SELECT oid,relname FROM pg_class WHERE relnamespace='curriculum'::regnamespace AND relkind IN ('i','S') ORDER BY oid"))
        self.assertEqual(rows,self.preserved_rows())

    def test_existing_active_order_constraints_and_placements_survive(self):
        install()
        query("INSERT INTO curriculum.quiz_course_links(id,quiz_id,free_course_id,free_course_week_id) VALUES(1,2517,'course','week')")
        # Reproduce verified existing schema but missing idempotency storage.
        query('DROP TABLE curriculum.free_course_authoring_idempotency')
        query('ALTER TABLE enrolment."Staff_users" DROP CONSTRAINT staff_users_access_extra_check')
        old=M.ACCESS_EXPRESSION.replace("'support',",'').replace(",'free-course-authoring'",'')
        query(f'ALTER TABLE enrolment."Staff_users" ADD CONSTRAINT staff_users_access_extra_check CHECK ({old})')
        before=self.preserved_rows()
        free_links=query('SELECT free_course_id,free_course_week_id FROM curriculum.quiz_course_links ORDER BY id')
        install()
        self.assertEqual(before,self.preserved_rows())
        self.assertEqual(free_links,query('SELECT free_course_id,free_course_week_id FROM curriculum.quiz_course_links ORDER BY id'))
        with connection.cursor() as cur:
            self.assertIn('active_display_order',M._constraint(cur,'curriculum.free_programme_components','free_components_week_display_order_uniq')[0])

    def test_active_duplicate_is_rejected_without_renumbering(self):
        install()
        before=self.preserved_rows()
        with self.assertRaises(IntegrityError),transaction.atomic():
            query("INSERT INTO curriculum.free_programme_components(id,free_module_id,display_order) VALUES('new','week',1)")
            query('SET CONSTRAINTS ALL IMMEDIATE')
        self.assertEqual(before,self.preserved_rows())

    def test_wrong_generated_expression_fails_and_rolls_back(self):
        query('ALTER TABLE curriculum.free_course_weeks ADD COLUMN active_display_order integer GENERATED ALWAYS AS (display_order) STORED')
        before=self.preserved_rows()
        with self.assertRaisesRegex(RuntimeError,'active_display_order'),transaction.atomic():
            install()
        self.assertEqual(before,self.preserved_rows())
        self.assertEqual(query("SELECT to_regclass('curriculum.free_course_authoring_idempotency')"),[(None,)])

    def test_old_global_order_constraint_is_not_silently_replaced(self):
        query('ALTER TABLE curriculum.free_course_weeks ADD CONSTRAINT free_course_weeks_course_display_order_uniq UNIQUE(course_id,display_order) DEFERRABLE INITIALLY DEFERRED')
        before=self.preserved_rows()
        with self.assertRaisesRegex(RuntimeError,'free_course_weeks_course_display_order_uniq'),transaction.atomic():
            install()
        self.assertEqual(before,self.preserved_rows())

    def test_unbounded_identifiers_are_not_narrowed(self):
        query('ALTER TABLE curriculum.quizzes ADD COLUMN free_course_week_id varchar; ALTER TABLE curriculum.quiz_course_links ADD COLUMN free_course_id varchar,ADD COLUMN free_course_week_id varchar')
        query('ALTER TABLE curriculum.free_courses ALTER COLUMN id TYPE varchar; ALTER TABLE curriculum.free_course_weeks ALTER COLUMN id TYPE varchar,ALTER COLUMN course_id TYPE varchar')
        long_id='x'*160
        query('INSERT INTO curriculum.free_courses VALUES(%s,1)',[long_id])
        query('INSERT INTO curriculum.free_course_weeks VALUES(%s,%s,0,NULL)',[long_id,long_id])
        query('UPDATE curriculum.quizzes SET free_course_week_id=%s WHERE id=2517',[long_id])
        query('INSERT INTO curriculum.quiz_course_links(id,quiz_id,free_course_id,free_course_week_id) VALUES(1,2517,%s,%s)',[long_id,long_id])
        install()
        self.assertEqual(query('SELECT free_course_week_id FROM curriculum.quizzes WHERE id=2517'),[(long_id,)])
        with connection.cursor() as cur:
            self.assertEqual(M._column(cur,'curriculum.quizzes','free_course_week_id')[0],'character varying')
            self.assertEqual(M._column(cur,'curriculum.quiz_course_links','free_course_id')[0],'character varying')

    def test_invalid_staff_data_aborts_without_repair(self):
        query('UPDATE enrolment."Staff_users" SET "Access_extra"=%s',['not-authorized'])
        before=self.preserved_rows()
        with self.assertRaisesRegex(RuntimeError,'staff access values'),transaction.atomic():
            install()
        self.assertEqual(before,self.preserved_rows())

    def test_wrong_index_aborts_and_recovery_succeeds(self):
        query('CREATE INDEX quiz_course_links_canonical_quiz_uniq ON curriculum.quiz_course_links(id)')
        before=self.preserved_rows()
        with self.assertRaisesRegex(RuntimeError,'quiz_course_links_canonical_quiz_uniq'),transaction.atomic():
            install()
        self.assertEqual(before,self.preserved_rows())
        # Test-fixture correction only, never an automatic migration repair.
        query('DROP INDEX curriculum.quiz_course_links_canonical_quiz_uniq')
        install()
        self.assertEqual(before,self.preserved_rows())

    def test_irreversible_state_and_failed_transaction_recovery(self):
        migration=M.Migration('0084_free_course_authoring_prerequisites','curriculum_api')
        state=ProjectState()
        self.assertEqual(state.models,migration.mutate_state(state).models)
        before=self.preserved_rows()
        with self.assertRaisesRegex(RuntimeError,'injected'),transaction.atomic():
            install()
            raise RuntimeError('injected after DDL before commit')
        self.assertEqual(before,self.preserved_rows())
        self.assertEqual(query("SELECT to_regclass('curriculum.free_course_authoring_idempotency')"),[(None,)])
        install()
        with self.assertRaises(IrreversibleError),connection.schema_editor() as editor:
            migration.unapply(state,editor)
        self.assertEqual(before,self.preserved_rows())

    def test_idempotency_constraints_enforce_exact_contract(self):
        install()
        query("""INSERT INTO curriculum.free_course_authoring_idempotency
            (staff_subject_id,operation,idempotency_key,request_sha256)
            VALUES(1,'free_course.create.v1','request-001',%s)""",['a'*64])
        with self.assertRaises(IntegrityError),transaction.atomic():
            query("""INSERT INTO curriculum.free_course_authoring_idempotency
            (staff_subject_id,operation,idempotency_key,request_sha256)
            VALUES(1,'free_course.create.v1','request-001',%s)""",['a'*64])
        with self.assertRaises(IntegrityError),transaction.atomic():
            query("UPDATE curriculum.free_course_authoring_idempotency SET state='completed'")
        self.assertEqual(query('SELECT count(*) FROM curriculum.free_course_authoring_idempotency'),[(1,)])

    def test_existing_wrong_fk_is_not_silently_adopted(self):
        query('ALTER TABLE curriculum.quizzes ADD COLUMN free_course_week_id varchar(128)')
        query('ALTER TABLE curriculum.quizzes ADD CONSTRAINT quizzes_free_course_week_fk FOREIGN KEY(free_course_week_id) REFERENCES curriculum.free_course_weeks(id) ON DELETE CASCADE')
        before=self.preserved_rows()
        with self.assertRaisesRegex(RuntimeError,'quizzes_free_course_week_fk'),transaction.atomic():
            install()
        self.assertEqual(before,self.preserved_rows())
        with connection.cursor() as cur:
            self.assertIn('CASCADE',M._constraint(cur,'curriculum.quizzes','quizzes_free_course_week_fk')[0])

    def test_same_fk_name_elsewhere_does_not_suppress_required_fk(self):
        query('CREATE TABLE curriculum.unrelated(id integer CONSTRAINT quizzes_free_course_week_fk CHECK(id>0))')
        install()
        with connection.cursor() as cur:
            self.assertTrue(M._constraint(cur,'curriculum.quizzes','quizzes_free_course_week_fk')[0].startswith('FOREIGN KEY'))
            self.assertTrue(M._constraint(cur,'curriculum.unrelated','quizzes_free_course_week_fk')[0].startswith('CHECK'))

    def test_existing_unvalidated_fk_requires_explicit_reconciliation(self):
        query('ALTER TABLE curriculum.quizzes ADD COLUMN free_course_week_id varchar(128)')
        query('ALTER TABLE curriculum.quizzes ADD CONSTRAINT quizzes_free_course_week_fk FOREIGN KEY(free_course_week_id) REFERENCES curriculum.free_course_weeks(id) ON UPDATE RESTRICT ON DELETE RESTRICT NOT VALID')
        with self.assertRaisesRegex(RuntimeError,'quizzes_free_course_week_fk'),transaction.atomic():
            install()
        with connection.cursor() as cur:
            self.assertFalse(M._constraint(cur,'curriculum.quizzes','quizzes_free_course_week_fk')[1])

    def test_existing_idempotency_rows_survive_replay_and_missing_index(self):
        install()
        query("""INSERT INTO curriculum.free_course_authoring_idempotency
            (staff_subject_id,operation,idempotency_key,request_sha256)
            VALUES(1,'free_course.create.v1','request-001',%s)""",['a'*64])
        before=query('SELECT * FROM curriculum.free_course_authoring_idempotency')
        query('DROP INDEX curriculum.free_course_authoring_idempotency_expiry_idx')
        install()
        self.assertEqual(before,query('SELECT * FROM curriculum.free_course_authoring_idempotency'))

    def test_existing_idempotency_schema_drift_aborts_without_losing_rows(self):
        install()
        query('ALTER TABLE curriculum.free_course_authoring_idempotency ALTER COLUMN state SET DEFAULT %s',['completed'])
        with self.assertRaisesRegex(RuntimeError,'columns/identity/defaults'),transaction.atomic():
            install()
        self.assertEqual(query("SELECT column_default FROM information_schema.columns WHERE table_schema='curriculum' AND table_name='free_course_authoring_idempotency' AND column_name='state'"),[("'completed'::character varying",)])

    def test_existing_idempotency_sequence_drift_is_not_silently_reset(self):
        install()
        query('ALTER SEQUENCE curriculum.free_course_authoring_idempotency_id_seq INCREMENT BY 2')
        with self.assertRaisesRegex(RuntimeError,'identity sequence definition'),transaction.atomic():
            install()
        self.assertEqual(query("SELECT seqincrement FROM pg_sequence WHERE seqrelid='curriculum.free_course_authoring_idempotency_id_seq'::regclass"),[(2,)])

    def test_0007_0008_continuation_preserves_placements_and_ownership(self):
        before=self.preserved_rows()
        install()
        with connection.schema_editor() as editor:
            import_module('quiz_api.migrations.0007_remove_quiz_defaults').remove_defaults(None,editor)
            import_module('quiz_api.migrations.0008_free_component_placements').install(None,editor)
        self.assertEqual(before,self.preserved_rows())
        self.assertEqual(query('SELECT quiz_id,component_id,unlinked_at IS NULL FROM curriculum.quiz_free_component_links ORDER BY quiz_id'),
                         [(2517,'video25a',False),(4388,'p4aud',True)])

    def test_exact_objects_under_nondefault_search_path(self):
        install()
        query('SET LOCAL search_path=curriculum,public')
        install()

    def test_django_apply_keeps_unmanaged_schema_state_explicit(self):
        migration=M.Migration('0084_free_course_authoring_prerequisites','curriculum_api')
        before=ProjectState()
        with connection.schema_editor() as editor:
            after=migration.apply(before,editor)
        self.assertEqual(before.models,after.models)
        self.assertEqual(query("SELECT to_regclass('curriculum.free_course_authoring_idempotency') IS NOT NULL"),[(True,)])
