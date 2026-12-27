from copy import deepcopy
import sqlite3
from unittest import TestCase
from unittest.mock import Mock

from learner_api.learner_plan_scope import read_scope, scoped_plan


class LearnerPlanScopeTests(TestCase):
    def test_moved_activity_requires_two_owned_weeks_in_the_same_plan_module(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.create_function('btrim', 1, str.strip)
        db.executescript("""
            ATTACH ':memory:' AS curriculum;
            ATTACH ':memory:' AS Learner;
            CREATE TABLE curriculum.modules(module_catalogue_id, status);
            CREATE TABLE curriculum.weeks(id, module_catalogue_id, status);
            CREATE TABLE curriculum.components(id, module_catalogue_id, week_id, status);
            CREATE TABLE Learner.learner_training_plan_modules(
                id, learner_id, curriculum_module_id, position, retired_at);
            CREATE TABLE Learner.learner_training_plan_weeks(
                id, plan_module_id, curriculum_week_id, position);
            CREATE TABLE Learner.learner_training_plan_components(
                id, plan_week_id, curriculum_component_id, position);
            INSERT INTO curriculum.modules VALUES ('M','active');
            INSERT INTO curriculum.weeks VALUES ('A','M','active'), ('B','M','active');
            INSERT INTO curriculum.components VALUES ('C','M','B','active');
            INSERT INTO Learner.learner_training_plan_modules VALUES
                (1,101,'M',1,NULL), (2,102,'M',1,NULL);
            INSERT INTO Learner.learner_training_plan_weeks VALUES (1,1,'A',1), (2,2,'B',1);
            INSERT INTO Learner.learner_training_plan_components VALUES (1,1,'C',1);
        """)
        db.execute('ALTER TABLE Learner.learner_training_plan_components ADD COLUMN retired_at TEXT')
        cursor = Mock()
        def query(sql, params):
            cursor.fetchall.return_value = db.execute(sql.replace('%s', '?'), params).fetchall()
        cursor.execute.side_effect = query
        def owned(active=True):
            return [row for row in read_scope(cursor, 101, active_only=active) if row[2]]
        self.assertEqual(owned(), [])
        db.execute("INSERT INTO Learner.learner_training_plan_weeks VALUES (3,1,'B',2)")
        self.assertEqual(owned(), [('M', 'A', 'C')])
        db.execute("UPDATE Learner.learner_training_plan_components SET retired_at='2026-12-26'")
        self.assertEqual(owned(), [])
        self.assertEqual(owned(False), [('M', 'A', 'C')])
        db.execute('UPDATE Learner.learner_training_plan_components SET retired_at=NULL')
        db.execute("UPDATE curriculum.weeks SET status='inactive' WHERE id='B'")
        self.assertEqual(owned(), [])
        self.assertEqual(owned(False), [('M', 'A', 'C')])
        db.execute("UPDATE curriculum.weeks SET module_catalogue_id='other' WHERE id='B'")
        self.assertEqual(owned(False), [])

    def test_parent_identity_preserves_complete_module_and_empty_weeks(self):
        plan = [{'moduleId': 'M1', 'weeks': [
            {'weekId': 'W1', 'components': [{'componentId': 'A'}, {'componentId': 'B'}]},
            {'weekId': 'W2', 'components': []}]},
            {'moduleId': 'M2', 'weeks': [{'weekId': 'W1', 'components': [{'componentId': 'A'}]}]}]
        before = deepcopy(plan)
        result = scoped_plan(plan, [('M1', 'W1', 'A'), ('M1', 'W1', 'B'), ('M1', 'W2', None)])
        self.assertEqual(result, [plan[0]])
        self.assertEqual(plan, before)

    def test_inactive_descendants_do_not_hide_assigned_parent(self):
        plan = [{'moduleId': 'M1', 'weeks': [{'weekId': 'W1', 'components': [{'componentId': 'A'}]}]}]
        self.assertEqual(scoped_plan(plan, [('M1', None, None)]), [{'moduleId': 'M1', 'weeks': []}])
        self.assertEqual(scoped_plan(plan, []), [])

    def test_active_uses_existing_status_rules_at_each_level_all_does_not(self):
        cursor = Mock()
        cursor.fetchall.return_value = []
        for active in (True, False):
            read_scope(cursor, 123, active_only=active)
            sql, params = cursor.execute.call_args.args
            self.assertEqual(params, [123])
            self.assertEqual(sql.count("<> 'inactive'"), 3 if active else 0)
            self.assertIn('w.module_catalogue_id=m.module_catalogue_id', sql)
            self.assertIn('c.week_id=w.id', sql)
            self.assertIn('pc.plan_week_id=pw.id', sql)
            self.assertNotIn('old_lms', sql)
