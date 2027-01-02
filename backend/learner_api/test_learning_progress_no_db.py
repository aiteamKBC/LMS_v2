"""Live programme counts reuse My Learning; all storage is synthetic/mocked."""
from collections import defaultdict
from copy import deepcopy
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from . import home_progress, learning_plan, learning_progress, my_learning, training_plan_dashboard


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
             patch('learner_api.subject_store.covers_for', return_value={}), \
             patch.object(my_learning, 'with_legacy_targets', return_value={}), \
             patch.object(my_learning, 'upcoming_links', return_value=[]), \
             patch.object(my_learning, 'journal_enabled', return_value=True), \
             patch.object(training_plan_dashboard, 'plan_planned_hours') as plan_hours:
            for stored, curriculum, expected in ((580, 135.5, 580), (0, 135.5, 0), (None, 135.5, 135.5),
                                                  (None, None, None)):
                with self.subTest(stored=stored, curriculum=curriculum):
                    plan_hours.reset_mock(return_value=True)
                    plan_hours.return_value = curriculum
                    catalogue = my_learning.read_catalogue(
                        source, 'commercial', {**owner, 'programme_planned_hours': stored},
                    )
                    self.assertEqual(catalogue['otjh']['planned'], expected)
                    self.assertEqual(plan_hours.call_count, int(stored is None))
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

    def test_replacement_module_counts_current_activities_and_keeps_previous_learning(self):
        context = learning_context()
        context[9]['replacement_courses'] = {'current:NEW': 'legacy:105'}
        context[6].add(('105', 'material:1'))
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                result = self.read(context, kind=kind)
                self.assertEqual(result['moduleTotals']['total'], 5)
                self.assertEqual(result['activities'], {'completed': 3, 'total': 12})
                module = next(m for m in result['modules'] if m['id'] == 'current:NEW')
                self.assertEqual((module['total'], module['completed'], module['percent']), (2, 1, 50))
                history = next(c for c in result['cards'] if c['id'] == 'legacy:105')
                self.assertEqual(history['previousLearningFor'], 'current:NEW')
                self.assertEqual((history['activityCount'], history['completedActivityCount']), (2, 1))

    def test_explicitly_grouped_history_without_a_replacement_keeps_existing_counts(self):
        context = learning_context()
        context[9]['previous_learning_groups'] = {'legacy:105': 'current:NEW'}
        result = self.read(context)
        self.assertEqual(result['activities'], {'completed': 2, 'total': 12})
        module = next(m for m in result['modules'] if m['id'] == 'current:NEW')
        self.assertEqual((module['total'], module['completed'], module['percent']), (4, 1, 25))

    def test_approved_replacement_credit_completes_the_current_activity_once(self):
        context = learning_context()
        context[9]['replacement_courses'] = {'current:NEW': 'legacy:105'}
        context[9]['replacement_settings'] = {'NEW-2': {'legacySettings': {'sourceLessonId': '1'}}}
        context[9]['progress_transfers'] = [{
            'courseRef': 'legacy:105', 'moduleId': 'NEW', 'status': 'approved',
            'percent': 50, 'hours': 0, 'recordIds': [],
            'matchedComponents': {'NEW-2': {
                'courseRef': 'legacy:105', 'activityId': 'catalogue:105:material:1',
                'sourceActivityId': 1, 'catalogueKind': 'material', 'completed': True,
            }},
        }]
        result = self.read(context)
        module = next(m for m in result['modules'] if m['id'] == 'current:NEW')
        self.assertEqual((module['total'], module['completed'], module['percent']), (2, 2, 100))
        self.assertEqual(result['moduleTotals']['completed'], 1)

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
                  'progress': 100, 'previousLearningFor': 'current:absent', 'replacementHistory': True}]
        before = deepcopy(cards)
        result = learning_progress.catalogue_progress(cards)
        self.assertEqual(result['moduleTotals'], {'completed': 1, 'total': 2})
        self.assertIsNone(result['modules'][0]['percent'])
        self.assertEqual(cards, before)


class HomeProgrammeProgressTests(SimpleTestCase):
    def test_home_counts_aptem_modules_once_without_changing_activity_progress(self):
        programme_cards = [
            {'id': 'current:M1', 'moduleId': 'M1', 'title': 'Current module',
             'activityCount': 2, 'completedActivityCount': 2, 'progress': 100},
            {'id': 'legacy:50', 'moduleId': 'M2', 'title': 'Previous learning',
             'activityCount': 2, 'completedActivityCount': 1, 'progress': 50},
            {'id': 'legacy:53', 'moduleId': 'A3', 'title': 'Grouped history',
             'activityCount': 1, 'completedActivityCount': 1, 'progress': 100,
             'previousLearningFor': 'current:M1', 'replacementHistory': True},
        ]
        aptem_rows = [
            {'module_catalogue_id': module_id, 'source_type': 'mba-legacy', 'source_id': ref}
            for module_id, ref in [('A1', '51'), ('A2', '52'), ('A3', '53'), ('A4', '54'),
                                   ('M2', '55'), ('IMPORTED-COPY', '50')]
        ] + [
            {'module_catalogue_id': 'M1', 'source_type': 'module_authoring'},
            {'module_catalogue_id': 'FREE', 'source_type': 'free_course'},
            {'module_catalogue_id': 'BUILDER-FREE', 'source_type': 'module_authoring'},
        ]
        catalogue = {'modules': programme_cards, 'freeCourseCards': [], 'assignedModuleIds': ['M1', 'M2']}
        free = {'modules': {'completed': 0, 'total': 1}, 'activities': {'completed': 0, 'total': 12}}
        audit = MagicMock()
        audit_cursor = audit.cursor.return_value.__enter__.return_value
        audit_cursor.fetchall.return_value = [('Aptem subject',)]
        metrics = {'programme': {'status': 'ready'}, 'otjh': {'actual': 0, 'planned': 10}}
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind), \
                 patch.object(home_progress, '_group_dates', return_value=(None, None, None)), \
                 patch.object(home_progress, 'connections', {'enrolment': MagicMock()}), \
                 patch.object(home_progress, 'rows', return_value=[]), \
                 patch.object(home_progress, 'lecture_register', return_value=[]), \
                 patch('learner_api.live_session_progress.read_live_credits', return_value=[]), \
                 patch.object(learning_plan, '_audit_connection', return_value=audit), \
                 patch.object(learning_plan, '_rows', return_value=aptem_rows), \
                 patch.object(my_learning, 'read_catalogue', return_value=catalogue), \
                 patch.object(home_progress, 'builder_free_courses',
                              return_value=[{'moduleId': 'BUILDER-FREE'}]) as builder, \
                 patch('learner_api.free_course_summary.read_free_course_summary', return_value=free):
                source = SimpleNamespace(pk=401, learner_type=kind, aptem_id='AP-401',
                                         learning_plan=[{'moduleId': 'M1'}],
                                         _canonical_profile={'id': 51, 'programme_planned_hours': 10})
                result = home_progress.read_home_progress(
                    source, kind, [], [], [], [], date(2026, 1, 1), canonical_metrics=metrics,
                )
                self.assertEqual(result['modules'], {'completed': 1, 'total': 6})
                self.assertEqual(result['activities'], {'completed': 4, 'total': 5})
                self.assertEqual(result['freeCourses'], free)
                builder.assert_called_once_with(
                    ['A1', 'A2', 'A3', 'A4', 'BUILDER-FREE', 'M1', 'M2'], include_content=False,
                )
                self.assertEqual(audit_cursor.execute.call_args.args[1], ['AP-401'])

    def test_home_counts_aptem_rows_in_programme_until_their_free_course_copies_are_assigned(self):
        source = SimpleNamespace(aptem_id='AP-401', free_courses=[])
        learning = {
            'moduleTotals': {'completed': 1, 'total': 2},
            'modules': [{'id': 'current:M1'}, {'id': 'current:M2'}],
            'cards': [{'id': 'current:M1'}, {'id': 'current:M2'}],
            'assignedModuleIds': ['M1', 'M2'],
        }
        aptem = [{'module_catalogue_id': module_id, 'source_type': 'mba-legacy', 'source_id': ref}
                 for ref, module_id in enumerate(('A1', 'A2', 'A3', 'A4'), 11)]
        marketing = {'freeCourseId': 'FREECOURSE-MOVE-A3', 'moduleId': 'FREE-MARKETING'}
        safeguarding = {'freeCourseId': 'FREECOURSE-MM-A4', 'moduleId': 'FREE-SAFEGUARDING'}
        unrelated = {'freeCourseId': 'FREECOURSE-MM-OTHER', 'moduleId': 'FREE-OTHER'}

        def assigned_courses(module_ids, **kwargs):
            return [course for course in (marketing, safeguarding, unrelated)
                    if course['moduleId'] in module_ids]

        with patch.object(home_progress, 'read_aptem_subject_rows', return_value=aptem), \
             patch.object(home_progress, 'builder_free_courses', side_effect=assigned_courses):
            learning['assignedModuleIds'].append('FREE-OTHER')
            self.assertEqual(home_progress.home_module_counts(source, learning), {'completed': 1, 'total': 6})
            learning['assignedModuleIds'].append('FREE-MARKETING')
            self.assertEqual(home_progress.home_module_counts(source, learning), {'completed': 1, 'total': 5})
            learning['assignedModuleIds'].append('FREE-SAFEGUARDING')
            self.assertEqual(home_progress.home_module_counts(source, learning), {'completed': 1, 'total': 4})
            learning['assignedModuleIds'].remove('FREE-SAFEGUARDING')
            source.free_courses = [{'freeCourseId': safeguarding['freeCourseId']}]
            self.assertEqual(home_progress.home_module_counts(source, learning), {'completed': 1, 'total': 4})

    def test_home_respects_explicit_module_selections(self):
        source = SimpleNamespace(aptem_id='AP-401', training_plan=[{'moduleId': 'M1', 'assignmentMode': 'explicit'}])
        totals = {'completed': 1, 'total': 1}
        with patch.object(home_progress, 'read_aptem_subject_rows') as read:
            self.assertEqual(home_progress.home_module_counts(source, {'moduleTotals': totals}), totals)
        read.assert_not_called()

    def test_home_only_adds_live_credit_missing_from_the_programme_total(self):
        source = SimpleNamespace(pk=401, _canonical_profile={'id': 51, 'programme_planned_hours': 10})
        records = [{'attendance_occurrence_id': 'RECORDED', 'module_ref': None,
                    'component_ref': None, 'accepted': True, 'actual_seconds': 9000}]
        recorded = {'occurrenceId': 'RECORDED', 'moduleId': 'M1', 'componentId': 'LIVE1',
                    'hours': 2.5, 'verifiedSeconds': 6300}
        new = {**recorded, 'occurrenceId': 'NEW', 'componentId': 'LIVE2'}
        metrics = home_progress.canonical_learning.metrics_from_records(records, {'2026-09': 10})
        with patch.object(home_progress, '_group_dates', return_value=(None, None, None)), \
             patch.object(home_progress, 'connections', {'enrolment': MagicMock()}), \
             patch.object(home_progress, 'rows', return_value=[]), \
             patch.object(home_progress, 'lecture_register', return_value=[]), \
             patch.object(learning_progress, 'read_learning_progress',
                          return_value={'activities': None, 'moduleTotals': None}), \
             patch('learner_api.live_session_progress.read_live_credits') as read_credits:
            for credits, expected in (([recorded], 2.5), ([recorded, new], 5)):
                with self.subTest(credits=credits):
                    read_credits.return_value = credits
                    result = home_progress.read_home_progress(
                        source, 'commercial', [], [], [], [('M1', 'Module')], date(2026, 10, 4),
                        canonical_metrics=metrics, canonical_records=records)
                    self.assertEqual(result['otjh']['actual'], expected)
                    self.assertEqual(result['otjh']['percent'], expected * 10)

    def test_home_uses_catalogue_counts_including_undated_and_preserves_other_metrics(self):
        for kind, source_id, owner_id in (('commercial', 401, 51), ('apprenticeship', 402, 52)):
            for status in ('ready', 'empty'):
                with self.subTest(kind=kind, source_id=source_id, status=status):
                    self.assert_home_progress(kind, source_id, owner_id, status)

    def test_home_uses_enrolment_hours_before_plan_hours_or_review_totals(self):
        with patch.object(home_progress, '_group_dates', return_value=(None, None, None)), \
             patch.object(home_progress, 'connections', {'enrolment': MagicMock()}), \
             patch.object(home_progress, 'rows', return_value=[]), \
             patch.object(home_progress, 'lecture_register', return_value=[]), \
             patch('learner_api.live_session_progress.read_live_credits', return_value=[]), \
             patch.object(training_plan_dashboard, 'plan_planned_hours') as plan_hours:
            for stored, curriculum, expected in ((580, 135.5, 580), (0, 135.5, 0), (None, 135.5, 135.5),
                                                  (None, None, None)):
                with self.subTest(stored=stored, curriculum=curriculum):
                    plan_hours.reset_mock(return_value=True)
                    plan_hours.return_value = curriculum
                    source = SimpleNamespace(pk=401, _canonical_profile={'id': 51, 'programme_planned_hours': stored})
                    result = home_progress.read_home_progress(
                        source, 'commercial', [], [], [], [], date(2026, 1, 1),
                        canonical_metrics={'otjh': {'actual': 10, 'planned': 588}},
                    )
                    self.assertEqual(result['otjh']['planned'], expected)
                    self.assertEqual(result['otjh']['percent'], round(1000 / expected, 2) if expected else None)
                    self.assertEqual(result['otjh']['actual'], 10)
                    self.assertEqual(plan_hours.call_count, int(stored is None))
            employer = home_progress.read_home_progress(
                source, 'commercial', [], [], [], [], date(2026, 1, 1),
                canonical_metrics={'otjh': {'actual': 10, 'planned': 588}}, use_learner_programme_plan=False,
            )
            self.assertEqual(employer['otjh']['planned'], 588)

    def assert_home_progress(self, kind, source_id, owner_id, status):
        owner = {'id': owner_id, 'programme_planned_hours': 10}
        source = SimpleNamespace(pk=source_id, learner_type=kind, _canonical_profile=owner)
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
             patch('learner_api.live_session_progress.read_live_credits', return_value=[]), \
             patch.object(learning_progress, 'read_learning_progress', return_value=snapshot) as shared:
            result = home_progress.read_home_progress(source, kind, [], [], [], [], date(2026, 1, 1),
                                                     canonical_metrics=metrics)
        self.assertEqual(result['activities'], snapshot['activities'])
        self.assertEqual(result['modules'], snapshot['moduleTotals'])
        self.assertEqual(result['freeCourses'], snapshot['freeCourses'])
        self.assertEqual(result['otjh'], {'actual': 4, 'submitted': 2, 'planned': 10, 'percent': 40,
                                          'missingPlannedActivities': 0})
        for field in ('period', 'assignments', 'lectures', 'undatedActivities'):
            self.assertEqual(result[field], home[field])
        shared.assert_called_once()
        self.assertEqual(shared.call_args.kwargs['owner'], owner)
        self.assertEqual(shared.call_args.args[1].enrolment_id, source_id)
        self.assertEqual(shared.call_args.args[1].pk, owner_id)
        self.assertTrue(shared.call_args.kwargs['include_free_courses'])
