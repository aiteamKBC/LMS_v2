"""Execute the current-assignment SQL on an isolated synthetic ownership tree."""
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock
from django.test import SimpleTestCase
from .student_activity import CURRENT_SUBJECTS_SQL
from .models import LearnerProfile


class AssignmentRetirementTests(SimpleTestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('PRAGMA foreign_keys=ON')
        for schema in ('Learner','curriculum'):
            self.db.execute(f"ATTACH DATABASE ':memory:' AS {schema}")
        self.db.create_function('btrim',1,lambda value:value.strip() if value is not None else None)
        self.db.executescript('''
            CREATE TABLE curriculum.modules(module_catalogue_id TEXT PRIMARY KEY,title TEXT,status TEXT);
            CREATE TABLE Learner.learners(id INTEGER PRIMARY KEY,enrolment_id INTEGER);
            CREATE TABLE Learner.learner_training_plan_modules(id INTEGER PRIMARY KEY,learner_id INTEGER,curriculum_module_id TEXT,retired_at TEXT);
            CREATE TABLE Learner.saved_evidence(id INTEGER PRIMARY KEY,plan_module_id INTEGER REFERENCES learner_training_plan_modules(id) ON DELETE RESTRICT);
            CREATE TABLE Learner.saved_progress(id INTEGER PRIMARY KEY,plan_module_id INTEGER REFERENCES learner_training_plan_modules(id),seconds INTEGER);
            INSERT INTO curriculum.modules VALUES('M','Legitimate Test module','active');
            INSERT INTO Learner.learners VALUES(1,101),(2,202);
            INSERT INTO Learner.learner_training_plan_modules VALUES(11,1,'M',NULL),(22,2,'M',NULL);
            INSERT INTO Learner.saved_evidence VALUES(5,11);
            INSERT INTO Learner.saved_progress VALUES(6,11,3600);
        ''')

    def current(self, owner):
        return self.db.execute(CURRENT_SUBJECTS_SQL.replace('%s','?'),[owner]).fetchall()

    def test_retirement_removes_only_current_access_preserving_history(self):
        original=self.current(101)
        self.assertEqual(original,[('M','Legitimate Test module')])
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute('DELETE FROM Learner.learner_training_plan_modules WHERE id=11')
        self.db.execute("UPDATE Learner.learner_training_plan_modules SET retired_at='2026-12-16T12:00:00Z' WHERE id=11")
        self.assertEqual(self.current(101),[])
        self.assertEqual(self.current(202),original)
        self.assertEqual(self.db.execute('SELECT * FROM Learner.saved_evidence').fetchall(),[(5,11)])
        self.assertEqual(self.db.execute('SELECT * FROM Learner.saved_progress').fetchall(),[(6,11,3600)])
        self.db.execute('UPDATE Learner.learner_training_plan_modules SET retired_at=NULL WHERE id=11')
        self.assertEqual(self.current(101),original)

    def test_training_plan_projection_excludes_retired_tree_without_deleting_it(self):
        retired=SimpleNamespace(retired_at='2026-12-16',weeks=Mock())
        active=SimpleNamespace(retired_at=None,module_ref='M',module_title='Title',weeks=Mock())
        active.weeks.all.return_value=[]
        owner=SimpleNamespace(plan_modules=Mock())
        owner.plan_modules.all.return_value=[retired,active]
        self.assertEqual(LearnerProfile.training_plan.fget(owner),[{'moduleId':'M','moduleTitle':'Title','weeks':[]}])
        retired.weeks.all.assert_not_called()
        self.assertEqual(owner.plan_modules.all.return_value,[retired,active])
