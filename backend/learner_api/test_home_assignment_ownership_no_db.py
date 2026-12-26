"""Execute Home's ownership predicate against isolated synthetic SQLite rows."""
import sqlite3
from datetime import date

from django.test import SimpleTestCase

from .overview_week import component_sql, merged_activities
from .home_progress import summarise_home


class HomeAssignmentOwnershipTests(SimpleTestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.create_function('btrim', 1, lambda value: value.strip() if value else value)
        self.db.executescript('''
            ATTACH DATABASE ':memory:' AS Learner;
            ATTACH DATABASE ':memory:' AS curriculum;
            CREATE TABLE Learner.learners(id INTEGER, enrolment_id INTEGER);
            CREATE TABLE Learner.learner_training_plan_modules(id INTEGER, learner_id INTEGER,
                curriculum_module_id TEXT, retired_at TEXT);
            CREATE TABLE Learner.learner_training_plan_weeks(id INTEGER, plan_module_id INTEGER, curriculum_week_id TEXT);
            CREATE TABLE Learner.learner_training_plan_components(id INTEGER, plan_week_id INTEGER, curriculum_component_id TEXT);
            CREATE TABLE curriculum.weeks(id TEXT, module_catalogue_id TEXT, status TEXT);
            CREATE TABLE curriculum.components(id TEXT, module_catalogue_id TEXT, week_id TEXT, type TEXT);
            INSERT INTO Learner.learners VALUES(7,101),(8,102);
            INSERT INTO Learner.learner_training_plan_modules VALUES(10,7,'M1',NULL),(20,8,'M1',NULL);
            INSERT INTO Learner.learner_training_plan_weeks VALUES(11,10,'OLD'),(12,10,'NEW'),(21,20,'OLD'),(22,20,'NEW');
            INSERT INTO curriculum.weeks VALUES('OLD','M1','active'),('NEW','M1','active');
            INSERT INTO curriculum.components VALUES('A','M1','NEW','assignment'),('B','M1','NEW','assignment'),
                ('C','M1','NEW','assignment'),('UNOWNED','M1','NEW','assignment'),('LESSON','M1','NEW','material');
            INSERT INTO Learner.learner_training_plan_components VALUES(1,11,'A'),(2,11,'B'),(3,12,'C'),
                (4,21,'UNOWNED'),(5,11,'LESSON');
        ''')

    def selected(self, owner=101):
        sql = component_sql("'[]'", learner_owned=True)
        marker = ' AND EXISTS (\n                SELECT 1 FROM "Learner".learners'
        predicate = sql[sql.index(marker):]
        return [r[0] for r in self.db.execute(
            'SELECT c.id FROM curriculum.components c WHERE 1=1' + predicate.replace('%s', '?') + ' ORDER BY c.id', [owner])]

    def test_owned_assignments_follow_their_current_week_without_duplicating_rows(self):
        self.db.execute("INSERT INTO Learner.learner_training_plan_components VALUES(6,11,'A')")
        self.assertEqual(self.selected(), ['A', 'B', 'C'])
        self.assertEqual(self.db.execute('SELECT plan_week_id FROM Learner.learner_training_plan_components WHERE id=1').fetchone()[0], 11)

    def test_another_learner_does_not_inherit_assignments(self):
        self.assertEqual(self.selected(102), ['UNOWNED'])
        self.assertEqual(self.selected(999), [])

    def test_missing_current_week_in_owned_module_does_not_grant_access(self):
        self.db.execute('DELETE FROM Learner.learner_training_plan_weeks WHERE id=12')
        self.assertEqual(self.selected(), [])

    def test_different_saved_module_does_not_grant_access(self):
        self.db.execute("UPDATE Learner.learner_training_plan_modules SET curriculum_module_id='M2' WHERE id=10")
        self.assertEqual(self.selected(), [])

    def test_inactive_saved_week_does_not_restore_moved_assignments(self):
        self.db.execute("UPDATE curriculum.weeks SET status='inactive' WHERE id='OLD'")
        self.assertEqual(self.selected(), ['C'])

    def test_retired_module_does_not_restore_moved_assignments(self):
        self.db.execute("UPDATE Learner.learner_training_plan_modules SET retired_at='2026-12-01' WHERE id=10")
        # The outer Home module query already excludes retired modules. Here
        # the new moved-assignment branch must independently fail closed.
        self.assertEqual(self.selected(), ['C'])

    def test_nonassignment_week_matching_is_unchanged(self):
        self.assertNotIn('LESSON', self.selected())

    def test_existing_tutor_decisions_produce_two_of_three(self):
        native = [{'id': key, 'module_id': 'M1', 'module_title': 'Synthetic', 'title': key,
                   'type': 'assignment', 'date': date(2026, 12, 1), 'expected_hours': 1}
                  for key in self.selected()]
        submissions = [{'activity_type': 'assignment', 'activity_id': key, 'component_ref': key,
                        'status': 'accepted', 'actual_time_hours': '1'} for key in ('A', 'B')]
        activities = list(merged_activities([], native, [], set(), {}))
        result = summarise_home(activities, native, [], submissions, [('M1', 'Synthetic')],
                                date(2026, 9, 1), date(2026, 12, 27), [])
        self.assertEqual(result['assignments'], {'completed': 2, 'total': 3})
