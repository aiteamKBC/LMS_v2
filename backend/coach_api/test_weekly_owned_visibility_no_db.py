"""Execute the owned-week selection SQL on synthetic in-memory records."""
import sqlite3
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from .weekly_learning import read_weekly_learning


class OwnedWeekVisibilityTests(SimpleTestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.create_function('btrim', 1, lambda value: value.strip() if value else value)
        self.db.executescript('''
            ATTACH DATABASE ':memory:' AS Learner;
            ATTACH DATABASE ':memory:' AS curriculum;
            CREATE TABLE Learner.learner_training_plan_modules
                (id INTEGER,learner_id INTEGER,curriculum_module_id TEXT,position INTEGER);
            CREATE TABLE Learner.learner_training_plan_weeks
                (id INTEGER,plan_module_id INTEGER,curriculum_week_id TEXT,position INTEGER);
            CREATE TABLE curriculum.weeks
                (id TEXT,week_number INTEGER,title TEXT,summary TEXT,learning_outcomes TEXT,
                 holiday_note_enabled BOOLEAN,holiday_note TEXT,status TEXT);
            INSERT INTO Learner.learner_training_plan_modules VALUES
                (1,17,'M1',1),(2,18,'M1',1),(3,17,'M2',2);
            INSERT INTO curriculum.weeks VALUES
                ('EMPTY',12,'Week 12','','[]',0,'','inactive'),
                ('CONTENT',12,'Authored week','Introduction','["Outcome"]',0,'','active'),
                ('NULL_STATUS',13,'Week 13','','[]',0,'',NULL),
                ('OTHER_OWNER',14,'Other owner','','[]',0,'','active'),
                ('OTHER_MODULE',15,'Other module','','[]',0,'','active'),
                ('UNASSIGNED',16,'Unassigned','','[]',0,'','active');
            INSERT INTO Learner.learner_training_plan_weeks VALUES
                (1,1,'EMPTY',12),(2,1,'CONTENT',12),(3,1,'NULL_STATUS',13),
                (4,2,'OTHER_OWNER',14),(5,3,'OTHER_MODULE',15);
            ALTER TABLE curriculum.weeks ADD COLUMN module_catalogue_id TEXT DEFAULT 'M1';
            ALTER TABLE curriculum.weeks ADD COLUMN display_order INTEGER;
            UPDATE curriculum.weeks SET display_order=week_number;
            UPDATE curriculum.weeks SET module_catalogue_id='M2' WHERE id='OTHER_MODULE';
        ''')

    def selected_authored(self, kind, *, physical_week_id=None):
        source = SimpleNamespace(pk=201, learner_type=kind,
            _canonical_profile={'id': 17, '_canonical_plan_only': True},
            _canonical_training_plan=[{'moduleId': 'M1'}])
        cursor = MagicMock()
        captured = {}

        def execute(sql, params):
            if 'JOIN "Learner".learner_training_plan_weeks' in sql:
                # Only parameter syntax changes; production joins, visibility,
                # ordering and learner/module predicates execute unchanged.
                sql = sql.replace('=ANY(%s)', ' IN (' + ','.join('?' for _ in params[1]) + ')')
                captured['rows'] = [dict(row) for row in self.db.execute(
                    sql.replace('%s', '?'), [params[0], *params[1]])]
            elif 'FROM curriculum.weeks WHERE module_catalogue_id=ANY(%s)' in sql:
                sql = sql.replace('=ANY(%s)', ' IN (' + ','.join('?' for _ in params[0]) + ')')
                captured['rows'] = [dict(row) for row in self.db.execute(sql, params[0])]

        cursor.execute.side_effect = execute
        def rows(_cursor):
            return captured.get('rows', [{'id': 'M1', 'title': 'Module',
                                         'start_date': None, 'end_date': None}])

        class SelectionCaptured(Exception):
            pass

        def schedule(_modules, _spine, counts, authored, **options):
            captured['counts'] = dict(counts)
            captured['authored'] = authored
            raise SelectionCaptured

        with patch('coach_api.weekly_learning.connections') as connections, \
             patch('learner_api.training_plan_dashboard.rows', side_effect=rows), \
             patch('learner_api.training_plan_dashboard.attach_curriculum_slots', side_effect=schedule):
            connections.__getitem__.return_value.cursor.return_value.__enter__.return_value = cursor
            with self.assertRaises(SelectionCaptured):
                read_weekly_learning(SimpleNamespace(source=source), physical_week_id=physical_week_id)
        return captured

    def test_current_selection_keeps_all_active_curriculum_weeks_without_reassigning_ownership(self):
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                result = self.selected_authored(kind)
                self.assertEqual(result['authored'][('M1', 12)]['id'], 'CONTENT')
                self.assertEqual(result['authored'][('M1', 12)]['learningOutcomes'], ['Outcome'])
                self.assertEqual(result['counts'], {'M1': 4})
                self.assertEqual([row['id'] for row in result['rows']],
                                 ['CONTENT', 'NULL_STATUS', 'OTHER_OWNER', 'UNASSIGNED'])
                self.assertNotIn('OTHER_MODULE', {row['id'] for row in result['rows']})
                self.assertNotIn('EMPTY', {row['id'] for row in result['rows']})
        self.assertEqual(self.db.execute('SELECT count(*) FROM curriculum.weeks').fetchone()[0], 6)
        self.assertEqual(self.db.execute('SELECT count(*) FROM Learner.learner_training_plan_weeks').fetchone()[0], 5)

    def test_explicit_physical_week_keeps_existing_historical_selection_population(self):
        result = self.selected_authored('commercial', physical_week_id='EMPTY')
        self.assertEqual({row['id'] for row in result['rows']}, {'EMPTY', 'CONTENT', 'NULL_STATUS'})
        self.assertEqual(result['authored'][('M1', 12)]['id'], 'EMPTY')
