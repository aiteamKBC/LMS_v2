"""Live programme counts reuse My Learning; all storage is synthetic/mocked."""
from collections import defaultdict
from copy import deepcopy
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from . import home_progress, learning_progress, my_learning


def learning_context():
    courses = [{'source_course_ref': str(ref), 'source_course_title': f'Course {ref}',
                'curriculum_module_ref': f'M{ref}'} for ref in range(100, 106)]
    definitions = [{'source_course_ref': c['source_course_ref'], 'source_activity_id': f'material:{i}',
                    'source_activity_title': f'Lesson {i}', 'source_payload': {}}
                   for c in courses for i in (1, 2)]
    current = [{'id': f'M{ref}', 'title': f'Course {ref}'} for ref in range(100, 105)]
    # A native course with the same title as unlinked old learning is independent.
    current.append({'id': 'NEW', 'title': 'Course 105'})
    components = [{'moduleId': m['id'], 'module': m['title'], 'componentId': f"{m['id']}-{i}",
                   'component': f'Lesson {i}', 'type': 'reading'} for m in current for i in (1, 2)]
    native = {'components': components, 'quizAttempts': [], 'videoProgress': [],
              'componentProgress': [{'componentId': 'NEW-1', 'kind': 'component', 'passed': True}]}
    metadata = {'modules': {}, 'current_subjects': current, 'record_ids': {},
                'imported_courses': {f'current:M{ref}': f'legacy:{ref}' for ref in range(100, 105)},
                'replacement_courses': {}, 'replacement_settings': {}, 'progress_transfers': [],
                'activity_dates': {}, 'covers': {}, 'free_course_module_ids': [], 'previous_learning_groups': {}}
    return ([], [m['id'] for m in current], [], native, courses, definitions,
            {('100', 'material:1')}, set(), defaultdict(float), metadata, [])


class LearningProgressTests(SimpleTestCase):
    def test_repeated_card_identity_counts_once_without_merging_matching_titles(self):
        card = {'id': 'current:M1', 'title': 'Shared title', 'activityCount': 4,
                'completedActivityCount': 2, 'progress': 50}
        other = {**card, 'id': 'current:M2'}
        cards = [card, dict(card), other]
        before = deepcopy(cards)
        result = learning_progress.catalogue_progress(cards)
        self.assertEqual(result['moduleTotals'], {'completed': 0, 'total': 2})
        self.assertEqual(result['activities'], {'completed': 4, 'total': 8})
        self.assertEqual([row['id'] for row in result['cards']], ['current:M1', 'current:M2'])
        self.assertEqual(cards, before)

    def read(self, context=None, kind='commercial', owner_id=17, source_id=201):
        context = context or learning_context()
        with patch.object(my_learning, 'load_context', return_value=deepcopy(context)) as load, \
             patch('learner_api.course_catalogue_display.read_export_placements', return_value=[]), \
             patch.object(my_learning.canonical, 'query', return_value=[
                 {'source_course_ref': '104', 'free_course_id': 'FREE-104'}]), \
             patch('learner_api.my_learning_ksbs.read_card_ksb_mappings', side_effect=AssertionError('Unneeded KSB read')), \
             patch.object(my_learning, 'upcoming_links', side_effect=AssertionError('Unneeded upcoming read')), \
             patch.object(my_learning.canonical, 'programme_planned_hours', side_effect=AssertionError('Unneeded hours read')):
            result = learning_progress.read_learning_progress(
                SimpleNamespace(pk=source_id, learner_type=kind),
                SimpleNamespace(pk=owner_id, enrolment_id=source_id), owner={'id': owner_id})
        self.assertEqual(load.call_args.args[0].pk, source_id)
        self.assertEqual(load.call_args.args[1], {'id': owner_id})
        return result

    def test_new_learners_without_imported_history_keep_their_native_progress(self):
        context = list(learning_context())
        context[1] = ['NEW']
        context[3]['components'] = [row for row in context[3]['components'] if row['moduleId'] == 'NEW']
        context[4], context[5], context[6] = [], [], set()
        context[9]['current_subjects'] = [{'id': 'NEW', 'title': 'Native course'}]
        context[9]['imported_courses'] = {}
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                result = self.read(context, kind=kind, source_id=402, owner_id=52)
                self.assertEqual(result['activities'], {'completed': 1, 'total': 2})
                self.assertEqual(result['moduleTotals'], {'completed': 0, 'total': 1})
                self.assertEqual(result['modules'][0]['id'], 'current:NEW')

    def test_history_only_learners_keep_owned_learning_without_a_current_plan(self):
        context = list(learning_context())
        context[1] = []
        context[3]['components'], context[3]['componentProgress'] = [], []
        context[9]['current_subjects'], context[9]['imported_courses'] = [], {}
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                result = self.read(context, kind=kind, source_id=403, owner_id=53)
                self.assertEqual(result['activities'], {'completed': 1, 'total': 10})
                self.assertEqual(result['moduleTotals'], {'completed': 0, 'total': 5})
                self.assertTrue(all(row['id'].startswith('legacy:') for row in result['modules']))

    def test_free_only_and_empty_learners_have_no_invented_programme_counts(self):
        context = list(learning_context())
        context[1] = ['NEW']
        context[3]['components'] = [row for row in context[3]['components'] if row['moduleId'] == 'NEW']
        context[4] = [row for row in context[4] if row['source_course_ref'] == '104']
        context[5] = [row for row in context[5] if row['source_course_ref'] == '104']
        context[6] = set()
        context[9].update(current_subjects=[{'id': 'NEW', 'title': 'Free course'}],
                          imported_courses={}, free_course_module_ids=['NEW'])
        empty = deepcopy(context)
        empty[1], empty[4], empty[5] = [], [], []
        empty[3]['components'], empty[3]['componentProgress'] = [], []
        empty[9].update(current_subjects=[], free_course_module_ids=[])
        for kind in ('commercial', 'apprenticeship'):
            for label, fixture in (('free-only', context), ('empty', empty)):
                with self.subTest(kind=kind, population=label):
                    result = self.read(fixture, kind=kind, source_id=404, owner_id=54)
                    self.assertEqual(result['activities'], {'completed': 0, 'total': 0})
                    self.assertEqual(result['moduleTotals'], {'completed': 0, 'total': 0})
                    self.assertEqual(result['modules'], [])

    def test_exact_imports_count_once_free_courses_are_separate_and_same_titles_stay_distinct(self):
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                result = self.read(kind=kind)
                self.assertEqual(result['moduleTotals'], {'completed': 0, 'total': 6})
                self.assertEqual(result['activities'], {'completed': 2, 'total': 12})
                by_id = {r['id']: r for r in result['modules']}
                self.assertEqual(set(by_id), {*(f'legacy:{i}' for i in (100, 101, 102, 103, 105)), 'current:NEW'})
                self.assertEqual(by_id['legacy:100']['percent'], 50)
                self.assertEqual(by_id['current:NEW']['percent'], 50)
                self.assertEqual(by_id['legacy:105']['percent'], 0)

    def test_native_free_course_and_its_completed_activities_are_outside_programme(self):
        context = learning_context()
        context[9]['free_course_module_ids'] = ['NEW']
        result = self.read(context)
        self.assertEqual(result['moduleTotals']['total'], 5)
        self.assertEqual(result['activities'], {'completed': 1, 'total': 10})

    def test_compact_catalogue_keeps_native_and_historical_free_progress_separate(self):
        context = learning_context()
        context[9]['free_course_module_ids'] = ['NEW']
        with patch.object(my_learning, 'load_context', return_value=context), \
             patch('learner_api.course_catalogue_display.read_export_placements', return_value=[]), \
             patch.object(my_learning.canonical, 'query', return_value=[
                 {'source_course_ref': '104', 'free_course_id': 'FREE-104'}]):
            result = my_learning.read_catalogue(SimpleNamespace(pk=201), 'commercial', {'id': 17}, progress_only=True)
        free = {card['id']: card for card in result['freeCourseCards']}
        self.assertEqual(set(free), {'current:NEW', 'legacy:104'})
        self.assertEqual(free['current:NEW']['completedActivityCount'], 1)
        self.assertEqual(free['legacy:104']['freeCourseId'], 'FREE-104')
        self.assertFalse(set(free).intersection(card['id'] for card in result['modules']))
        self.assertEqual(result['assignedModuleIds'], context[1])

    def test_counts_match_the_actual_main_catalogue_after_free_course_routing(self):
        source = SimpleNamespace(pk=201, learner_type='commercial', cohort='', group='')
        owner = {'id': 17, 'name': 'Synthetic learner'}
        with patch.object(my_learning, 'load_context', side_effect=lambda *a, **kw: deepcopy(learning_context())), \
             patch('learner_api.course_catalogue_display.read_export_placements', return_value=[]), \
             patch.object(my_learning.canonical, 'query', return_value=[
                 {'source_course_ref': '104', 'free_course_id': 'FREE-104'}]), \
             patch('learner_api.my_learning_ksbs.read_card_ksb_mappings', return_value={}), \
             patch('learner_api.my_learning_activity.card_teaching_activity', return_value={}), \
             patch.object(my_learning, 'with_legacy_targets', return_value={}), \
             patch.object(my_learning, 'upcoming_links', return_value=[]), \
             patch.object(my_learning.canonical, 'targets_for', return_value={}):
            catalogue = my_learning.read_catalogue(source, 'commercial', owner)
            shared = learning_progress.read_learning_progress(source,
                SimpleNamespace(pk=17, enrolment_id=201), owner=owner)
        visible = [c for c in catalogue['modules'] if not c.get('freeCourseId')]
        self.assertEqual(shared['activities'], {
            'completed': sum(c['completedActivityCount'] for c in visible),
            'total': sum(c['activityCount'] for c in visible)})
        self.assertEqual(shared['moduleTotals']['total'], len(visible))
        self.assertEqual({m['id']: m['percent'] for m in shared['modules']},
                         {c['id']: c['progress'] for c in visible})

    def test_missing_owned_history_and_ambiguous_imports_are_not_silently_merged(self):
        context = list(learning_context())
        context[4] = [c for c in context[4] if c['source_course_ref'] != '100']
        context[5] = [d for d in context[5] if d['source_course_ref'] != '100']
        ids = {m['id'] for m in self.read(context)['modules']}
        self.assertIn('current:M100', ids)
        self.assertNotIn('legacy:100', ids)
        context = learning_context()
        context[9]['imported_courses']['current:M101'] = 'legacy:100'
        ids = {m['id'] for m in self.read(context)['modules']}
        self.assertTrue({'legacy:100', 'current:M100', 'current:M101'}.issubset(ids))

    def test_pending_transfer_preserves_frozen_history_and_approved_transfer_uses_current_content(self):
        context = learning_context()
        transfer = {'courseRef': 'legacy:100', 'moduleId': 'M100', 'status': 'pending',
                    'percent': 60, 'hours': 3, 'activityCount': 5, 'completedActivityCount': 3, 'recordIds': []}
        context[9]['progress_transfers'] = [transfer]
        pending = {m['id']: m for m in self.read(context)['modules']}
        self.assertEqual(pending['legacy:100']['total'], 5)
        self.assertEqual(pending['legacy:100']['completed'], 3)
        self.assertEqual(pending['legacy:100']['percent'], 60)
        transfer['status'] = 'approved'
        context[3]['componentProgress'].append({'componentId': 'M100-2', 'kind': 'component', 'passed': True})
        approved = {m['id']: m for m in self.read(context)['modules']}
        self.assertNotIn('legacy:100', approved)
        self.assertEqual(approved['current:M100']['completed'], 1)
        self.assertEqual(approved['current:M100']['total'], 2)

    def test_continuation_adds_only_later_teaching_to_owned_import(self):
        context = learning_context()
        for definition in context[5]:
            if definition['source_course_ref'] == '100':
                definition['source_activity_title'] = 'Lesson 01/01/2026'
        context[9]['activity_dates'] = {
            'M100-1': {'date': '2025-12-01', 'date_source': 'builder_week'},
            'M100-2': {'date': '2026-02-01', 'date_source': 'builder_week'}}
        result = {m['id']: m for m in self.read(context)['modules']}
        self.assertEqual(result['legacy:100']['total'], 3)
        self.assertNotIn('current:M100', result)

    def test_successor_progress_uses_current_activities_and_retains_history_in_programme(self):
        context = learning_context()
        context[9]['replacement_courses'] = {'current:NEW': 'legacy:105'}
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                result = self.read(context, kind=kind)
                self.assertEqual(result['moduleTotals'], {'completed': 0, 'total': 5})
                self.assertEqual(result['activities'], {'completed': 2, 'total': 12})
                module = next(m for m in result['modules'] if m['id'] == 'current:NEW')
                self.assertEqual((module['total'], module['completed'], module['percent']), (2, 1, 50))
                old = next(c for c in result['cards'] if c['id'] == 'legacy:105')
                self.assertEqual(old['previousLearningFor'], 'current:NEW')
                self.assertEqual((old['activityCount'], old['completedActivityCount']), (2, 0))

    def test_completed_successor_is_complete_even_when_previous_learning_is_unfinished(self):
        context = learning_context()
        context[9]['replacement_courses'] = {'current:NEW': 'legacy:105'}
        context[3]['componentProgress'].append({'componentId': 'NEW-2', 'kind': 'component', 'passed': True})
        result = self.read(context)
        self.assertEqual(result['moduleTotals'], {'completed': 1, 'total': 5})
        self.assertEqual(result['activities'], {'completed': 3, 'total': 12})
        module = next(m for m in result['modules'] if m['id'] == 'current:NEW')
        self.assertEqual((module['total'], module['completed'], module['percent']), (2, 2, 100))

    def test_empty_successor_does_not_inherit_previous_learning_completion(self):
        context = learning_context()
        context[9]['replacement_courses'] = {'current:NEW': 'legacy:105'}
        context[3]['components'] = [c for c in context[3]['components'] if c['moduleId'] != 'NEW']
        context[6].update({('105', 'material:1'), ('105', 'material:2')})
        result = self.read(context)
        module = next(m for m in result['modules'] if m['id'] == 'current:NEW')
        self.assertEqual((module['total'], module['completed'], module['percent']), (0, 0, None))
        self.assertEqual(result['moduleTotals'], {'completed': 0, 'total': 5})
        self.assertEqual(result['activities'], {'completed': 3, 'total': 10})

    def test_grouped_exact_import_keeps_its_existing_aggregate(self):
        context = learning_context()
        # An ambiguous import remains visible as native cards, not a successor.
        context[9]['imported_courses'].update({'current:NEW': 'legacy:105', 'current:M100': 'legacy:105'})
        context[9]['previous_learning_groups'] = {'legacy:105': 'current:NEW'}
        result = self.read(context)
        module = next(m for m in result['modules'] if m['id'] == 'current:NEW')
        self.assertEqual((module['total'], module['completed'], module['percent']), (4, 1, 25))

    def test_successor_counts_reproduce_reported_totals_without_mutating_cards(self):
        cards = [
            {'id': 'current:NEW', 'title': 'Current course', 'source': 'current',
             'activityCount': 588, 'completedActivityCount': 527, 'progress': 89.63},
            {'id': 'legacy:1', 'title': 'Previous course', 'source': 'legacy',
             'previousLearningFor': 'current:NEW', 'activityCount': 560,
             'completedActivityCount': 54, 'progress': 9.64},
        ]
        before = deepcopy(cards)
        result = learning_progress.catalogue_progress(cards)
        self.assertEqual(result['modules'], [{'id': 'current:NEW', 'title': 'Current course',
                                             'total': 588, 'completed': 527, 'percent': 89.63}])
        self.assertEqual(result['activities'], {'completed': 581, 'total': 1148})
        self.assertEqual(result['cards'], before)
        self.assertEqual(cards, before)

    def test_learner_results_are_not_cached_or_shared_and_undated_work_counts(self):
        original = learning_context()
        another = deepcopy(original)
        another[6].clear()
        another[3]['componentProgress'] = []
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                self.assertEqual(self.read(original, kind=kind, source_id=401, owner_id=51)['activities'],
                                 {'completed': 2, 'total': 12})
                self.assertEqual(self.read(another, kind=kind, source_id=402, owner_id=52)['activities'],
                                 {'completed': 0, 'total': 12})
                self.assertEqual(self.read(original, kind=kind, source_id=401, owner_id=51)['activities']['completed'], 2)

    def test_empty_modules_are_not_completed_and_missing_group_parent_retains_history(self):
        cards = [{'id': 'current:EMPTY', 'title': 'Empty', 'activityCount': 0, 'completedActivityCount': 0, 'progress': 0},
                 {'id': 'legacy:1', 'title': 'Old', 'activityCount': 1, 'completedActivityCount': 1,
                  'progress': 100, 'previousLearningFor': 'current:absent'}]
        before = deepcopy(cards)
        result = learning_progress.catalogue_progress(cards)
        self.assertEqual(result['moduleTotals'], {'completed': 1, 'total': 2})
        self.assertIsNone(result['modules'][0]['percent'])
        self.assertEqual(cards, before)

    def test_module_id_only_caller_plan_keeps_unstarted_native_activities_for_both_kinds(self):
        from .learning_plan import install_canonical_training_plan_modules
        from .learner_detail import _plan_owned_placements

        for kind, owner_id, source_id in (('commercial', 51, 401), ('apprenticeship', 52, 402)):
            with self.subTest(kind=kind):
                context = list(deepcopy(learning_context()))
                module_ids = ['M100', 'M101', 'M102', 'NEW']
                context[1] = module_ids
                context[3]['components'] = [c for c in context[3]['components'] if c['moduleId'] in module_ids]
                context[3]['componentProgress'] = []
                context[4] = context[4][:3]
                context[5] = [d for d in context[5] if d['source_course_ref'] in {'100', '101', '102'}]
                context[9]['current_subjects'] = [m for m in context[9]['current_subjects'] if m['id'] in module_ids]
                cursor = MagicMock()
                cursor.__enter__.return_value = cursor
                cursor.fetchall.return_value = [
                    (index, mid, mid, index, f'W-{mid}', 'Teaching week', f'{mid}-{i}', f'{mid}-{i}')
                    for index, mid in enumerate(module_ids, 1) for i in (1, 2)]
                profile = SimpleNamespace(pk=owner_id, enrolment_id=source_id)
                cached_plan = [{'moduleId': mid} for mid in module_ids]
                source = SimpleNamespace(pk=source_id, learner_type=kind, _canonical_training_plan=cached_plan)

                def load(projected_source, owner, **kwargs):
                    # Reproduce the real installer and content ownership boundary:
                    # an id-only plan otherwise short-circuits the tree read.
                    plan = install_canonical_training_plan_modules(projected_source, profile)
                    owned = set(_plan_owned_placements(plan)[0])
                    data = deepcopy(context)
                    data[3]['components'] = [c for c in data[3]['components'] if c['componentId'] in owned]
                    return data

                with patch('learner_api.learning_plan.connections', {'enrolment': SimpleNamespace(cursor=lambda: cursor)}), \
                     patch.object(my_learning, 'load_context', side_effect=load), \
                     patch('learner_api.course_catalogue_display.read_export_placements', return_value=[]), \
                     patch.object(my_learning.canonical, 'query', return_value=[]):
                    snapshot = learning_progress.read_learning_progress(source, profile, owner={'id': owner_id})
                self.assertEqual(snapshot['activities'], {'completed': 1, 'total': 8})
                self.assertEqual(snapshot['moduleTotals'], {'completed': 0, 'total': 4})
                native = next(m for m in snapshot['modules'] if m['id'] == 'current:NEW')
                self.assertEqual((native['completed'], native['total']), (0, 2))
                cursor.execute.assert_called_once()
                self.assertEqual(cursor.execute.call_args.args[1], [owner_id])
                self.assertIs(source._canonical_training_plan, cached_plan)
                self.assertEqual(cached_plan, [{'moduleId': mid} for mid in module_ids])


class HomeProgrammeProgressTests(SimpleTestCase):
    def test_home_uses_catalogue_counts_including_undated_and_preserves_other_metrics(self):
        for kind, source_id, owner_id in (('commercial', 401, 51), ('apprenticeship', 402, 52)):
            for status in ('ready', 'empty'):
                with self.subTest(kind=kind, source_id=source_id, status=status):
                    self.assert_home_progress(kind, source_id, owner_id, status)

    def assert_home_progress(self, kind, source_id, owner_id, status):
        source = SimpleNamespace(pk=source_id, learner_type=kind, _canonical_profile={'id': owner_id})
        cursor = MagicMock()
        connection = SimpleNamespace(cursor=lambda: cursor)
        home = {'period': {'start': None, 'end': '2026-01-01'}, 'activities': None,
                'assignments': None, 'lectures': {'completed': 1, 'total': 3},
                'modules': {'completed': 0, 'total': 12}, 'undatedActivities': 4,
                'otjh': {'actual': 0, 'submitted': 2, 'planned': 10, 'percent': 0}}
        metrics = {'programme': {'status': status, 'completed': 6, 'total': 99},
                   'otjh': {'actual': 4, 'planned': 10}}
        snapshot = {'activities': {'completed': 3, 'total': 7}, 'moduleTotals': {'completed': 1, 'total': 2},
                    'freeCourses': {'modules': {'completed': 0, 'total': 3}, 'activities': {'completed': 3, 'total': 146}}}
        with patch.object(home_progress, '_group_dates', return_value=(None, None, None)), \
             patch.object(home_progress, 'connections', {'enrolment': connection}), \
             patch.object(home_progress, 'rows', return_value=[]), \
             patch.object(home_progress, 'lecture_register', return_value=[]), \
             patch.object(home_progress, 'summarise_home', return_value=home), \
             patch('learner_api.home_free_courses.actual_hours', return_value=1.5), \
             patch('learner_api.monthly_actuals.monthly_snapshot', return_value=None), \
             patch.object(learning_progress, 'read_learning_progress', return_value=snapshot) as shared:
            result = home_progress.read_home_progress(source, kind, [], [], [], [], date(2026, 1, 1),
                                                     canonical_metrics=metrics, visible_catalogue=True)
        self.assertEqual(result['activities'], snapshot['activities'])
        self.assertEqual(result['modules'], snapshot['moduleTotals'])
        self.assertEqual(result['freeCourses'], snapshot['freeCourses'])
        self.assertEqual(result['otjh'], {'actual': 4, 'submitted': 2, 'planned': 10, 'percent': 40,
                                          'missingPlannedActivities': 0, 'freeCourseActual': 1.5})
        for field in ('period', 'assignments', 'lectures', 'undatedActivities'):
            self.assertEqual(result[field], home[field])
        shared.assert_called_once()
        self.assertEqual(shared.call_args.kwargs['owner'], {'id': owner_id})
        self.assertEqual(shared.call_args.args[1].enrolment_id, source_id)
        self.assertEqual(shared.call_args.args[1].pk, owner_id)
        self.assertTrue(shared.call_args.kwargs['include_free_courses'])
