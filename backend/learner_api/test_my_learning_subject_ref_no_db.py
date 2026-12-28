"""Synthetic subject-reference regressions; no database or external service reads."""
from contextlib import closing
from copy import deepcopy
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from . import my_learning


class StopAfterSubjectResolution(Exception):
    pass


class MyLearningSubjectReferenceTests(SimpleTestCase):
    def test_confirmed_free_history_survives_live_imports_and_missing_catalogue_rows(self):
        safeguarding = {'id': 'legacy:89537', 'moduleId': 'MOD-202608220A19E33C5552', 'source': 'legacy'}
        marketing = {'id': 'legacy:102420', 'moduleId': 'MOD-20260822DE3E29E1444E', 'source': 'legacy'}
        cards = [
            safeguarding,
            marketing,
            {**marketing, 'id': 'current:MOD-20260822DE3E29E1444E', 'source': 'current'},
            {'id': 'legacy:200000', 'moduleId': marketing['moduleId'], 'source': 'legacy'},
        ]
        with patch.object(my_learning.canonical, 'query', return_value=[]):
            self.assertEqual(my_learning.historical_free_course_ids(cards), {
                'legacy:89537': 'FREECOURSE-MM-MOD-202608220A19E33C5552',
                'legacy:102420': 'legacy:102420',
            })
            self.assertEqual(my_learning.historical_free_course_ids([
                {**marketing, 'moduleId': 'UNRELATED'}, {**safeguarding, 'previousLearningFor': 'current:M1'},
            ]), {})

    def test_free_course_import_lookup_preserves_live_and_ambiguous_history(self):
        with closing(sqlite3.connect(':memory:')) as db:
            db.row_factory = sqlite3.Row
            db.create_function('btrim', 1, lambda value: value.strip())
            db.executescript('''
                ATTACH DATABASE ':memory:' AS curriculum;
                ATTACH DATABASE ':memory:' AS "MBA";
                CREATE TABLE curriculum.source_courses (
                    id integer, source_course_ref text, curriculum_module_ref text,
                    source_system text, deleted_at text
                );
                CREATE TABLE "MBA".course_curriculum (course_id integer, module_id text);
                CREATE TABLE curriculum.free_courses (id text, status text);
                CREATE TABLE curriculum.modules (
                    module_catalogue_id text, source_type text, status text
                );
                INSERT INTO "MBA".course_curriculum VALUES
                    (50, 'M50'), (60, 'M60'), (70, 'M70'), (80, 'M80'), (90, 'M90'), (90, 'M91');
                INSERT INTO curriculum.source_courses
                    SELECT DISTINCT course_id, cast(course_id AS text), NULL, 'old_lms', NULL
                    FROM "MBA".course_curriculum;
                INSERT INTO curriculum.free_courses VALUES
                    ('FREECOURSE-MBA-M50', 'active'), ('FREECOURSE-MM-M60', 'active'),
                    ('FREECOURSE-MM-M70', 'inactive'), ('FREECOURSE-MM-M80', ' INACTIVE '),
                    ('FREECOURSE-MBA-M90', 'active');
                INSERT INTO curriculum.modules VALUES ('M60', 'module_authoring', 'active');
            ''')

            def query(sql, params):
                return db.execute(sql.replace('%s', '?'), params).fetchall()

            cards = [{'id': f'legacy:{ref}', 'source': 'legacy'} for ref in (50, 60, 70, 80, 90)]
            with patch.object(my_learning.canonical, 'query', side_effect=query):
                self.assertEqual(my_learning.historical_free_course_ids(cards), {'legacy:50': 'FREECOURSE-MBA-M50'})
                for status in ('active', None, '', 'legacy'):
                    with self.subTest(module_status=status):
                        db.execute('UPDATE curriculum.modules SET status=?', [status])
                        self.assertEqual(my_learning.historical_free_course_ids(cards),
                                         {'legacy:50': 'FREECOURSE-MBA-M50'})
                db.execute("UPDATE curriculum.modules SET status=' INACTIVE '")
                self.assertEqual(my_learning.historical_free_course_ids(cards), {
                    'legacy:50': 'FREECOURSE-MBA-M50', 'legacy:60': 'FREECOURSE-MM-M60',
                })

    def test_catalogue_marks_only_verified_historical_free_courses(self):
        cards = [
            {'id': 'current:M1', 'title': 'Programme module', 'source': 'current',
             'activityCount': 2, 'completedActivityCount': 1, 'progress': 50},
            {'id': 'legacy:50', 'title': 'Shared title', 'source': 'legacy',
             'activityCount': 4, 'completedActivityCount': 1, 'progress': 25},
            {'id': 'legacy:60', 'title': 'Shared title', 'source': 'legacy',
             'activityCount': 2, 'completedActivityCount': 0, 'progress': 0},
            {'id': 'legacy:70', 'title': 'Programme history', 'source': 'legacy',
             'previousLearningFor': 'current:M1', 'activityCount': 3,
             'completedActivityCount': 0, 'progress': 0},
        ]
        metadata = {'modules': {}, 'current_subjects': [], 'record_ids': [], 'covers': {}}
        context = ([], [], [], {}, [], [], set(), set(), {}, metadata, [])
        source = SimpleNamespace(pk=7, cohort='', group='')
        for kind in ('commercial', 'apprenticeship'):
            with (
                self.subTest(kind=kind),
                patch.object(my_learning, 'load_context', return_value=context),
                patch.object(my_learning, 'assemble_cards', return_value=(deepcopy(cards), {})),
                patch.object(my_learning.canonical, 'query', return_value=[
                    {'source_course_ref': '50', 'free_course_id': 'FREECOURSE-MBA-M50'},
                ]) as read,
                patch.object(my_learning.canonical, 'targets_for', return_value={}),
                patch.object(my_learning, 'journal_enabled', return_value=False),
                patch.object(my_learning, 'upcoming_links', return_value=[]),
                patch('learner_api.my_learning_ksbs.read_card_ksb_mappings', return_value={}),
                patch('learner_api.my_learning_activity.card_teaching_activity', return_value={}),
            ):
                result = my_learning.read_catalogue(source, kind, {'name': 'Synthetic learner'})

                self.assertEqual(read.call_args.args[1], ['50', '60'])
                self.assertEqual([card['id'] for card in result['modules']],
                                 ['current:M1', 'legacy:50', 'legacy:60', 'legacy:70'])
                self.assertEqual({card['id']: card['freeCourseId'] for card in result['modules']
                                  if 'freeCourseId' in card}, {'legacy:50': 'FREECOURSE-MBA-M50'})
                self.assertEqual(result['modules'][1]['completedActivityCount'], 1)

    def test_whitespace_in_authored_title_does_not_create_unlinked_duplicate(self):
        authored_title = 'Ray  - Project Management Professional (Apprenticeship) - PCP'
        display_title = 'Ray - Project Management Professional (Apprenticeship) - PCP'
        native = {
            'modules': [authored_title],
            'components': [{'moduleId': 'M1', 'module': authored_title,
                            'componentId': 'C1', 'component': 'Synthetic lesson'}],
            'quizAttempts': [],
        }
        metadata = {'imported_courses': {}, 'replacement_courses': {},
                    'replacement_settings': {}, 'progress_transfers': [], 'activity_dates': {}}

        cards, _ = my_learning.assemble_cards(
            native, [{'id': 'M1', 'title': display_title}], [], [], set(), set(), {},
            metadata, [], {}, [], search='synthetic',
        )

        self.assertEqual([card['id'] for card in cards], ['current:M1'])

    def test_old_unlinked_link_resolves_to_unique_assigned_module_before_loading(self):
        source = SimpleNamespace(
            training_plan=None,
            learning_plan=[{'moduleId': 'M1', 'moduleTitle': 'Ray  - PCP', 'weeks': []}],
        )
        with patch.object(my_learning, 'load_context', side_effect=StopAfterSubjectResolution) as load:
            with self.assertRaises(StopAfterSubjectResolution):
                my_learning.read_module(source, 'commercial', {'id': 7}, 'unlinked:Ray  - PCP')

        load.assert_called_once_with(source, {'id': 7}, 'current:M1')

    def test_ambiguous_or_explicit_idless_title_keeps_original_reference(self):
        for plan in (
            [{'moduleId': 'M1', 'moduleTitle': 'Ray - PCP'},
             {'moduleId': 'M2', 'moduleTitle': 'Ray  - PCP'}],
            [{'moduleId': 'M1', 'moduleTitle': 'Ray - PCP'},
             {'moduleId': None, 'moduleTitle': 'Ray  - PCP'}],
        ):
            with self.subTest(plan=plan):
                source = SimpleNamespace(training_plan=None, learning_plan=plan)
                with patch.object(my_learning, 'load_context', side_effect=StopAfterSubjectResolution) as load:
                    with self.assertRaises(StopAfterSubjectResolution):
                        my_learning.read_module(source, 'commercial', {'id': 7}, 'unlinked:Ray  - PCP')
                load.assert_called_once_with(source, {'id': 7}, 'unlinked:Ray  - PCP')

    def test_empty_unlinked_title_does_not_resolve_to_untitled_assignment(self):
        source = SimpleNamespace(training_plan=None,
                                 learning_plan=[{'moduleId': 'M1', 'moduleTitle': ''}])
        with patch.object(my_learning, 'load_context', side_effect=StopAfterSubjectResolution) as load:
            with self.assertRaises(StopAfterSubjectResolution):
                my_learning.read_module(source, 'commercial', {'id': 7}, 'unlinked:')
        load.assert_called_once_with(source, {'id': 7}, 'unlinked:')
