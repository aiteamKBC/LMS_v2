"""Synthetic current-assignment regressions on a verified disposable cluster."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import psycopg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from learner_api.assignment_marking import current_assignment_submissions_sql
from learner_api import marking_tally
import test_activity_revision_owner_postgres as cluster


def run_tests(config, directory):
    class AssignmentMarkingTests(unittest.TestCase):
        def setUp(self):
            self.db = psycopg.connect(**config, connect_timeout=5)
            self.addCleanup(self.db.close)
            self.addCleanup(self.db.rollback)
            actual = self.db.execute("SELECT current_database(),current_setting('data_directory'),current_setting('neon.branch_id',true)").fetchone()
            if actual[0] != config['dbname'] or Path(actual[1]).resolve() != directory or actual[2] is not None:
                raise RuntimeError('Unexpected test database')
            self.db.execute('''CREATE SCHEMA "Learner"; CREATE SCHEMA curriculum;
                CREATE TABLE "Learner".learners(id bigint,learner_type text);
                CREATE TABLE curriculum.modules(module_catalogue_id text,status text);
                CREATE TABLE curriculum.weeks(id text,module_catalogue_id text,status text);
                CREATE TABLE curriculum.components(id text,week_id text,module_catalogue_id text,type text,status text);
                CREATE TABLE "Learner".learner_training_plan_modules(id bigint,learner_id bigint,curriculum_module_id text,retired_at timestamptz);
                CREATE TABLE "Learner".learner_training_plan_weeks(id bigint,plan_module_id bigint,curriculum_week_id text);
                CREATE TABLE "Learner".learner_training_plan_components(id bigint,plan_week_id bigint,curriculum_component_id text);
                CREATE TABLE "Learner".learner_progress_entries(id bigint,learner_id bigint,plan_component_id bigint,
                    curriculum_component_fk text,deleted_at timestamptz,free_course_ref text,free_component_ref text,
                    accepted boolean,component_link_status text);
                CREATE TABLE "Learner".learning_reflection_submissions(id text,learner_id bigint,learner_kind text,
                    activity_type text,activity_id text,component_ref text,plan_component_id bigint,progress_entry_id bigint,
                    status text,assignment_topic_id text,full_submission jsonb DEFAULT '{}',learning_reflection text,
                    coach_feedback text,reviewed_by text,reviewed_at timestamptz,submitted_at timestamptz);
                INSERT INTO "Learner".learners VALUES(10,'commercial'),(20,'apprenticeship');
                INSERT INTO curriculum.modules VALUES('M','active');
                INSERT INTO curriculum.weeks VALUES('W','M','active'),('W2','M','active');
                INSERT INTO curriculum.components VALUES('A','W','M','assignment','active');
                INSERT INTO "Learner".learner_training_plan_modules VALUES(1,10,'M',NULL),(2,20,'M',NULL);
                INSERT INTO "Learner".learner_training_plan_weeks VALUES(1,1,'W'),(2,2,'W');
                INSERT INTO "Learner".learner_training_plan_components VALUES(1,1,'A'),(2,2,'A');
                INSERT INTO "Learner".learner_progress_entries VALUES(100,10,1,NULL,NULL,NULL,NULL,true,'linked');
                INSERT INTO "Learner".learning_reflection_submissions
                    (id,learner_id,learner_kind,activity_type,activity_id,component_ref,plan_component_id,progress_entry_id,status,assignment_topic_id)
                    VALUES('s1',10,'commercial','assignment','A','A',1,100,'accepted','1');''')

        def tally(self, owner=10):
            with patch.object(marking_tally, 'connections', {'enrolment': self.db}):
                return marking_tally.compute_tally(owner)

        def test_linked_plan_without_direct_fk_is_counted(self):
            self.assertEqual(self.tally()['accepted_assignments'], 1)

        def test_resolved_label_has_identical_relationship_semantics(self):
            self.db.execute("UPDATE \"Learner\".learner_progress_entries SET component_link_status='resolved_to_current_component',curriculum_component_fk='A'")
            self.assertEqual(self.tally()['accepted_assignments'], 1)

        def test_pending_progress_acceptance_is_not_tutor_acceptance(self):
            self.db.execute("UPDATE \"Learner\".learning_reflection_submissions SET status='submitted_for_tutor_review'")
            self.assertEqual(self.tally()['accepted_assignments'], 0)
            self.assertEqual(self.db.execute('SELECT accepted FROM "Learner".learner_progress_entries').fetchone(), (True,))

        def test_returned_assignment_is_rejected_once(self):
            self.db.execute("UPDATE \"Learner\".learning_reflection_submissions SET status='referred'")
            self.db.execute('''INSERT INTO "Learner".learning_reflection_submissions
                (id,learner_id,learner_kind,activity_type,activity_id,component_ref,plan_component_id,status,assignment_topic_id)
                VALUES('optional',10,'commercial','assignment','A','A',1,'draft','2')''')
            self.assertEqual(self.tally()['rejected_assignments'], 1)

        def test_topics_and_attempt_history_do_not_duplicate_assignment(self):
            self.db.execute('''INSERT INTO "Learner".learning_reflection_submissions
                (id,learner_id,learner_kind,activity_type,activity_id,component_ref,plan_component_id,status,assignment_topic_id,full_submission)
                VALUES('s2',10,'commercial','assignment','A','A',1,'accepted','2','{"assignmentAttemptHistory":[{},{}]}'),
                      ('s3',10,'commercial','assignment','A','A',1,'draft','3','{}')''')
            self.assertEqual(self.tally()['accepted_assignments'], 1)

        def test_current_verdict_wins_over_accepted_attempt_history(self):
            self.db.execute('''UPDATE "Learner".learning_reflection_submissions SET status='submitted_for_tutor_review',
                full_submission='{"assignmentAttemptHistory":[{"status":"accepted"}]}' ''')
            self.assertEqual(self.tally()['accepted_assignments'], 0)

        def test_deleted_and_free_progress_are_excluded(self):
            for changes in ("deleted_at=now()", "free_course_ref='F',free_component_ref='FC'"):
                with self.db.transaction(force_rollback=True):
                    self.db.execute('UPDATE "Learner".learner_progress_entries SET '+changes)
                    self.assertEqual(self.tally()['accepted_assignments'], 0)

        def test_retired_module_and_inactive_parents_are_excluded(self):
            for statement in ('UPDATE "Learner".learner_training_plan_modules SET retired_at=now()',
                "UPDATE curriculum.components SET status='inactive'", "UPDATE curriculum.weeks SET status='inactive'",
                "UPDATE curriculum.modules SET status='inactive'"):
                with self.db.transaction(force_rollback=True):
                    self.db.execute(statement)
                    self.assertEqual(self.tally()['accepted_assignments'], 0)

        def test_wrong_progress_and_plan_owners_fail_closed(self):
            for statement in ('UPDATE "Learner".learner_progress_entries SET learner_id=20',
                'UPDATE "Learner".learning_reflection_submissions SET plan_component_id=2',
                "UPDATE \"Learner\".learning_reflection_submissions SET learner_kind='apprenticeship'"):
                with self.db.transaction(force_rollback=True):
                    self.db.execute(statement)
                    self.assertEqual(self.tally()['accepted_assignments'], 0)
            self.assertEqual(self.tally(20)['accepted_assignments'], 0)

        def test_moved_component_requires_its_current_week_in_same_owned_module(self):
            self.db.execute("UPDATE curriculum.components SET week_id='W2'")
            self.assertEqual(self.tally()['accepted_assignments'], 0)
            self.db.execute("INSERT INTO \"Learner\".learner_training_plan_weeks VALUES(3,1,'W2')")
            self.assertEqual(self.tally()['accepted_assignments'], 1)

        def test_decision_can_exist_before_progress_and_refresh_never_writes(self):
            self.db.execute('UPDATE "Learner".learning_reflection_submissions SET progress_entry_id=NULL')
            with patch.object(marking_tally, 'connections', {'enrolment': self.db}):
                self.assertEqual(marking_tally.refresh_tally(10)['accepted_assignments'], 1)
            # No legacy counter columns exist in this schema: an UPDATE fails.
            self.assertEqual(self.db.execute('SELECT count(*) FROM '+current_assignment_submissions_sql()+' s').fetchone(), (1,))

    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(AssignmentMarkingTests))
    return int(not result.wasSuccessful() or bool(result.skipped))


if __name__ == '__main__':
    # Keep disposable files under an existing repository root directory.
    cluster.ROOT=ROOT/'backend'
    os.environ.setdefault('LMS_TEST_PG_BIN',r'C:\Program Files\PostgreSQL\18\bin')
    cluster.run_tests=run_tests
    raise SystemExit(cluster.main())
