"""Employer parity against real learner readers with synthetic storage facts."""
from contextlib import contextmanager, ExitStack
from copy import deepcopy
from datetime import date
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, RequestFactory
from django.db import DatabaseError

from . import (canonical_learning as canonical, dashboard_tabs, dashboard_overview,
               dashboard_training, employer_learning, employer_portal, learning_plan,
               identity, overview_week, training_plan_dashboard as schedule)
from .journal_sources import learner_journal_reads, enabled
from old_otjh.service import ServiceError


DEFAULT_PLAN = object()


def catalogue_connection(rows=()):
    cursor = MagicMock()
    cursor.db = SimpleNamespace(vendor='sqlite')
    cursor.__enter__.return_value = cursor
    cursor.fetchall.return_value = list(rows)
    return SimpleNamespace(cursor=lambda: cursor)


class EmployerCatalogueKsbTests(SimpleTestCase):
    def test_saved_catalogue_codes_keep_typed_course_identity_and_explicit_empty_mappings(self):
        from . import my_learning_ksbs as ksbs
        definitions = [{'source_course_ref': course, 'source_activity_id': activity} for course, activity in
                       [('8', 'material:90'), ('8', 'quiz:90'), ('9', 'material:90'), ('8', 'material:90')]]
        rows = [
            {'source_course_ref': '8', 'source_activity_id': 'material:90', 'mappings': [{'code': 'K1'}, {'code': 'k1'}]},
            {'source_course_ref': '8', 'source_activity_id': 'quiz:90', 'mappings': ['S1']},
            {'source_course_ref': '9', 'source_activity_id': 'material:90', 'mappings': []},
        ]
        with patch.object(ksbs.canonical, 'query', return_value=rows) as query:
            result = ksbs.read_catalogue_ksb_mappings({'id': 17}, definitions)
        self.assertEqual(result, {'catalogue:8:material:90': {'K1'}, 'catalogue:8:quiz:90': {'S1'},
                                  'catalogue:9:material:90': set()})
        self.assertEqual(query.call_args.args[1], [['8', '8', '9'], ['material:90', 'quiz:90', 'material:90'], 17])

    def test_absent_or_invalid_source_data_cannot_become_zero_required_points(self):
        from . import my_learning_ksbs as ksbs
        rows = [{'source_course_ref': '8', 'source_activity_id': f'material:{i}', 'mappings': mapping}
                for i, mapping in enumerate((None, [{'description': 'No code'}], {'wrong': 'shape'}))]
        with patch.object(ksbs.canonical, 'query', return_value=rows):
            self.assertEqual(ksbs.read_catalogue_ksb_mappings({'id': 17}, [
                {'source_course_ref': '8', 'source_activity_id': 'material:1'}]), {})
        with patch.object(ksbs.canonical, 'query') as query:
            self.assertEqual(ksbs.read_catalogue_ksb_mappings({'id': 17}, []), {})
        query.assert_not_called()

    def test_employer_card_counts_unstarted_saved_requirements_and_preserves_recorded_mappings(self):
        from . import my_learning, my_learning_ksbs as ksbs
        definitions = [{'source_course_ref': '8', 'source_activity_id': f'material:{i}'} for i in (1, 2, 3)]
        items = [{'activity_id': f'catalogue:8:material:{i}', 'completed': i == 1} for i in (1, 2, 3)]
        metadata = {'modules': {'M1': {}}, 'current_subjects': [], 'record_ids': {}}
        context = ([], [], [], {'components': []}, [], definitions, set(), set(), {}, metadata, [])
        saved = {'catalogue:8:material:1': {'K1', 'K2'}, 'catalogue:8:material:2': {'S1', 'S2'},
                 'catalogue:8:material:3': {'B1'}}
        recorded = {'catalogue:8:material:1': {'K1'}, 'catalogue:8:material:3': set()}

        def assemble(*_args, ksb_mappings=None, **_kwargs):
            return [{'id': 'current:M1', 'ksbProgress': ksbs.card_ksb_progress(items, ksb_mappings)}], {}

        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind), patch.object(my_learning, 'load_context', return_value=context), \
                 patch.object(ksbs, 'read_card_ksb_mappings', return_value=deepcopy(recorded)), \
                 patch.object(ksbs, 'read_catalogue_ksb_mappings', return_value=deepcopy(saved)), \
                 patch.object(my_learning, 'assemble_cards', side_effect=assemble):
                payload = my_learning.read_catalogue(SimpleNamespace(), kind, {'id': 17}, card_metrics_only=True)
            self.assertEqual(payload['modules'][0]['ksbProgress'],
                             {'completed': 1, 'total': 3, 'percent': 33.33, 'status': 'ready'})


class EmployerModuleHoursTests(SimpleTestCase):
    def test_employer_session_target_uses_six_hours_and_preserves_missing_counts(self):
        from .employer_performance import session_planned_hours
        self.assertEqual(session_planned_hours({'sessions_number': 21, 'total_otjh': 168}), 126)
        self.assertEqual(session_planned_hours({'sessions_number': 0}), 0)
        self.assertIsNone(session_planned_hours({}))
        self.assertIsNone(session_planned_hours({'sessions_number': -1}))

    def test_missing_ksb_mapping_diagnostics_reach_only_the_matching_employer_module(self):
        from .employer_performance import module_learning_metrics
        metric = {'status': 'unavailable', 'reason': 'activity_points_missing',
                  'completed': None, 'total': None, 'unmappedActivities': 3,
                  'mappedCompleted': 8, 'mappedTotal': 15}
        cards = [{'id': 'legacy:8', 'moduleId': 'M1', 'ksbProgress': metric},
                 {'id': 'current:M2', 'ksbProgress': {'status': 'ready', 'completed': 0, 'total': 5}},
                 {'id': 'current:M3', 'ksbProgress': {'status': 'empty', 'completed': 0, 'total': 0}}]
        modules = [{'id': card['id']} for card in cards] + [{'id': 'current:unmatched'}]
        original = deepcopy(cards)
        for kind in ('apprenticeship', 'commercial'):
            with self.subTest(kind=kind), patch('learner_api.my_learning.read_catalogue', return_value={'modules': cards}):
                result = module_learning_metrics(SimpleNamespace(), kind, {'id': 17}, modules)
            self.assertIsNone(result['legacy:8']['ksb'])
            self.assertEqual(result['legacy:8']['ksbMapping'], {
                'missingActivities': 3, 'mappedCompleted': 8, 'mappedTotal': 15})
            self.assertEqual(result['current:M2']['ksb'], {'completed': 0, 'total': 5})
            self.assertEqual(result['current:M3']['ksb'], {'completed': 0, 'total': 0})
            for identity in ('current:M2', 'current:M3', 'current:unmatched'):
                self.assertNotIn('ksbMapping', result[identity])
        self.assertEqual(cards, original)

    def test_observer_projection_keeps_the_catalogue_activity_counts_and_progress(self):
        from . import my_learning
        from .employer_performance import module_learning_metrics
        card = {'id': 'current:M1', 'moduleId': 'M1', 'actualHours': 12,
                'activityCount': 67, 'completedActivityCount': 7, 'progress': 10.45}
        metadata = {'modules': {'M1': {'id': 'M1'}}, 'current_subjects': [], 'record_ids': []}
        context = ([], [], [], {'components': []}, [], [], set(), set(), {}, metadata, [])
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind), \
                 patch.object(my_learning, 'load_context', return_value=context), \
                 patch.object(my_learning, 'assemble_cards', return_value=([deepcopy(card)], {})), \
                 patch('learner_api.my_learning_ksbs.read_card_ksb_mappings', return_value={}):
                result = module_learning_metrics(SimpleNamespace(), kind, {},
                    [{'id': 'current:M1', 'moduleId': 'M1'}])
                self.assertEqual(result['current:M1']['activityProgress'],
                                 {'completed': 7, 'total': 67, 'percent': 10.45})

    def test_imported_card_uses_exact_curriculum_target_without_changing_actual_hours(self):
        from .employer_performance import module_learning_metrics
        module = {'id': 'legacy:8', 'moduleId': 'M1', 'detail': {'total_otjh': 10}}
        card = {'id': 'legacy:8', 'moduleId': 'M1', 'actualHours': 12, 'planModule': None}
        before = deepcopy(card)
        with patch('learner_api.my_learning.read_catalogue', return_value={'modules': [card]}):
            result = module_learning_metrics(SimpleNamespace(), 'commercial', {'id': 17}, [module])
        self.assertEqual(result['legacy:8']['hoursProgress'], {'actual': 12, 'planned': 10})
        self.assertEqual(card, before)

    def test_existing_card_target_including_zero_is_preserved(self):
        from .employer_performance import module_learning_metrics
        for planned in (0, 20):
            with self.subTest(planned=planned):
                card = {'id': 'current:M1', 'actualHours': 5, 'planModule': {'total_otjh': planned}}
                module = {'id': 'current:M1', 'detail': {'total_otjh': 10}}
                with patch('learner_api.my_learning.read_catalogue', return_value={'modules': [card]}):
                    result = module_learning_metrics(SimpleNamespace(), 'apprenticeship', {}, [module])
                self.assertEqual(result['current:M1']['hoursProgress'], {'actual': 5, 'planned': planned})

    def test_missing_values_stay_unknown_and_another_modules_card_cannot_supply_hours(self):
        from .employer_performance import module_learning_metrics
        modules = [{'id': 'legacy:8', 'moduleId': 'M1', 'detail': {}},
                   {'id': 'current:M2', 'moduleId': 'M2', 'detail': {'total_otjh': 10}}]
        card = {'id': 'legacy:8', 'moduleId': 'M1', 'actualHours': None, 'planModule': None}
        with patch('learner_api.my_learning.read_catalogue', return_value={'modules': [card]}):
            result = module_learning_metrics(SimpleNamespace(), 'commercial', {}, modules)
        self.assertEqual(result['legacy:8']['hoursProgress'], {'actual': None, 'planned': None})
        self.assertIsNone(result['current:M2']['hoursProgress'])
        self.assertNotIn('activityProgress', result['current:M2'])


class EmployerLearningParityTests(SimpleTestCase):
    @contextmanager
    def fixture(self, plan=DEFAULT_PLAN, planned=None, today=date(2026, 10, 15), imported=False):
        canonical_plan = ([{'moduleId': 'M1'}, {'moduleId': 'M2'}]
                          if plan is DEFAULT_PLAN else list(plan or []))
        owner = {'id': 17, 'enrolment_id': 265, 'start_date': date(2026, 9, 1), 'end_date': date(2026, 11, 30)}
        source = SimpleNamespace(id=265, pk=265, employer_id=9, programme='Synthetic programme', group='G1',
                                 email='learner@example.test',
                                 training_plan=None if plan is DEFAULT_PLAN else plan, learning_plan=None,
                                 start_date=owner['start_date'], end_date=owner['end_date'])
        source._canonical_training_plan = canonical_plan
        profile = SimpleNamespace(pk=17, enrolment_id=265)
        module_data = {mid: {'id': mid, 'title': mid, 'start_date': '2027-01-01', 'end_date': '2027-12-31',
                            'total_otjh': hours, 'educational_session_count': 0}
                       for mid, hours in (('M1', 40), ('M2', 60))}
        records = [{'id': 1, 'kind': 'component', 'module_ref': 'M1', 'component_ref': 'C1',
                    'accepted': True, 'completed': True, 'reporting_month': '2026-10', 'actual_seconds': 3600, 'ksbs': []}]

        def facts(*_args, **_kwargs):
            ids = learning_plan._effective_plan_ids(source, {})
            native = {'components': [dict(componentId=cid, moduleId=mid, module=mid, type='reading')
                       for mid, cid in (('M1', 'C1'), ('M1', 'C2'), ('M2', 'C3')) if mid in ids],
                      # Repeated completion must not count twice; C2/C3 are unstarted.
                      'componentProgress': [{'componentId': 'C1', 'kind': 'component', 'passed': True}] * 2,
                      'videoProgress': [], 'quizAttempts': []}
            activity = None
            if imported:
                activity = {'subjects': [{'id': 8, 'name': 'Imported module', 'module_id': 'M1'}],
                            'activities': [{'group_id': 8, 'activity_id': 9, 'completed': True},
                                           {'group_id': 8, 'activity_id': 9, 'completed': True}],
                            'activity_sources': {}}
            return {'activity': activity, 'detail': native,
                    'metadata': {'current_subjects': [{'id': mid, 'title': mid} for mid in ids],
                                 'builder_subjects': {}, 'activity_dates': {}}}

        def metrics(*_args, **_kwargs):
            result = canonical.metrics_from_records(records, {})
            result['otjh']['planned'] = planned  # persisted programme field, including explicit zero
            return {source.pk: result}

        def catalogue(*_args, **_kwargs):
            cards = []
            for subject in dashboard_overview.overview_subjects(facts()):
                total = len(subject['activities'])
                completed = sum(a['completed'] for a in subject['activities'])
                cards.append({**{key: subject.get(key) for key in ('id', 'title', 'moduleId')},
                              'activityCount': total, 'completedActivityCount': completed,
                              'progress': round(completed / total * 100, 2) if total else 0})
            return {'modules': cards, 'freeCourseCards': [], 'assignedModuleIds': ['M1', 'M2']}

        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchone.return_value = (100,)
        cursor.description = [(name,) for name in ('id', 'total_otjh', 'weeks_number', 'source_type')]
        cursor.fetchall.return_value = [('M1', 40, None, ''), ('M2', 60, None, '')]
        connection = SimpleNamespace(cursor=lambda: cursor, vendor='sqlite')
        with ExitStack() as stack:
            stack.enter_context(patch(
                'learner_api.learning_plan.install_canonical_training_plan_modules',
                side_effect=lambda source, profile: setattr(
                    source, '_canonical_training_plan', canonical_plan,
                ),
            ))
            stack.enter_context(patch(
                'learner_api.learning_plan.install_canonical_training_plan_module_ids',
                side_effect=lambda source, profile: setattr(
                    source, '_canonical_training_plan', canonical_plan,
                ),
            ))
            for target, value in (
                ('learner_api.canonical_learning.require_profile', owner),
                ('learner_api.identity.learner_profile_for_source', profile),
                ('learner_api.learning_plan._preset_ids_for', ['M1', 'M2']),
                ('learner_api.canonical_learning.curriculum_module_ids_for', []),
                ('learner_api.training_plan_dashboard.builder_subject_links', {}),
                ('learner_api.canonical_learning.entries_for', records),
                ('learner_api.canonical_learning.targets_for', {}),
                ('learner_api.canonical_learning.query', []),
                ('learner_api.monthly_actuals.snapshot', None),
                ('learner_api.training_plan_dashboard._plan_session_rows', []),
                ('learner_api.training_plan_dashboard.plan_reviews', []),
                ('learner_api.training_plan_dashboard.current_coach', {'coach_name': 'Coach', 'coach_email': ''}),
                ('learner_api.overview_week.read_week', {}),
                ('learner_api.attendance_lectures.lecture_register', []),
                ('learner_api.dashboard_overview.saved_attendance_rows', ([], [])),
                ('learner_api.dashboard_overview.saved_attendance_hours', []),
                ('learner_api.attendance._summarize_attendance', None),
                ('django.utils.timezone.localdate', today),
            ):
                stack.enter_context(patch(target, return_value=value))
            stack.enter_context(patch.object(schedule, 'connections', {'enrolment': connection}))
            stack.enter_context(patch.object(dashboard_overview, 'connections', {'enrolment': connection}))
            stack.enter_context(patch.object(dashboard_training, 'connections', {'enrolment': connection}))
            # This fixture contains only programme modules. Exercise the real
            # Free Course exclusion reader against an empty synthetic mapping.
            stack.enter_context(patch('learner_api.dashboard_course_visibility.connections',
                                     {'enrolment': catalogue_connection()}))
            stack.enter_context(patch.object(employer_learning, 'connections', {'enrolment': catalogue_connection()}))
            for target in ('learner_api.dashboard_overview.module_rows', 'learner_api.dashboard_training.module_rows'):
                stack.enter_context(patch(target, side_effect=lambda cur, ids: {mid: module_data[mid] for mid in ids}))
            stack.enter_context(patch.object(canonical, 'metrics_bulk', side_effect=metrics))
            stack.enter_context(patch.object(dashboard_tabs, 'learning_projection', side_effect=facts))
            stack.enter_context(patch('learner_api.my_learning.read_catalogue', side_effect=catalogue))
            stack.enter_context(patch('learner_api.free_course_summary.read_free_course_summary', return_value={
                'modules': {'completed': 0, 'total': 3}, 'activities': {'completed': 3, 'total': 146}}))
            stack.enter_context(patch.object(dashboard_training, 'learning_facts',
                side_effect=lambda *a, **kw: (dashboard_overview.overview_subjects(facts()), facts()['detail'])))
            yield source, owner, profile

    def compare(self, source, tab):
        request = RequestFactory().get('/employer/', {'month': '2026-10'})
        with learner_journal_reads():
            baseline = dashboard_tabs.read_tab(deepcopy(source), 'commercial', tab, request)
        actual = employer_learning.read_dashboard(deepcopy(source), 'commercial', tab, request)
        if tab == 'overview':
            self.assertEqual(baseline.pop('freeCourses')['modules']['total'], 3)
            self.assertNotIn('freeCourses', actual)
        self.assertEqual(actual, baseline)
        self.assertFalse(enabled())
        return actual

    def test_delivery_history_gap_keeps_learning_facts_and_marks_attendance_unknown(self):
        from .live_attendance_reporting import AttendanceHistoryUnavailable
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind), self.fixture() as (source, owner, profile):
                request = RequestFactory().get('/employer/')
                healthy = employer_learning.read_dashboard(source, kind, 'overview', request)
                with patch.object(dashboard_overview, 'saved_attendance_rows',
                                  side_effect=AttendanceHistoryUnavailable('Verified history required')):
                    partial = employer_learning.read_dashboard(source, kind, 'overview', request)
                    self.assertEqual(partial['attendanceUnavailable'], 'delivery-history')
                    self.assertIsNone(partial['attendance'])
                    self.assertEqual(len(partial['modules']), 2)
                    self.assertTrue(all(module['attendance'] is None for module in partial['modules']))
                    for field in ('metrics', 'hours', 'programme', 'reviews'):
                        self.assertEqual(partial[field], healthy[field])
                    self.assertEqual(partial['modules'], healthy['modules'])
                    # The learner's existing strict contract remains unchanged.
                    with self.assertRaises(AttendanceHistoryUnavailable):
                        dashboard_tabs.read_tab(source, kind, 'overview', request)

    def test_unrelated_database_errors_still_fail_the_employer_projection(self):
        with self.fixture() as (source, *_), patch.object(dashboard_overview, 'saved_attendance_rows',
                                                        side_effect=DatabaseError('Storage offline')):
            with self.assertRaises(DatabaseError):
                employer_learning.read_dashboard(source, 'commercial', 'overview', RequestFactory().get('/'))

    def test_employer_performance_includes_learner_wide_legacy_submissions_only_when_requested(self):
        from . import employer_performance
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind), self.fixture() as (source, *_):
                with patch.object(employer_performance, 'legacy_assignment_count', return_value=12) as legacy, \
                     patch.object(employer_performance, 'module_learning_metrics',
                                  return_value={'current:M1': {}, 'current:M2': {}}):
                    baseline = employer_learning.read_dashboard(source, kind, 'overview', RequestFactory().get('/'))
                    legacy.assert_not_called()
                    self.assertNotIn('legacyAssignments', baseline)
                    actual = employer_learning.read_dashboard(source, kind, 'overview',
                                                              RequestFactory().get('/?performance=1'))
                legacy.assert_called_once_with(kind, source.pk)
                self.assertEqual(actual['legacyAssignments'], {'submitted': 12})
                self.assertTrue(all(row['assignments'] == {'submitted': 0, 'total': 0}
                                    for row in actual['modules']))
                for field in ('metrics', 'hours', 'programme', 'reviews', 'attendance'):
                    self.assertEqual(actual[field], baseline[field])

    def test_employer_activity_progress_matches_my_learning_including_unstarted_catalogue_items(self):
        from . import employer_performance
        for kind in ('commercial', 'apprenticeship'):
            for card_id in ('current:M1', 'legacy:8'):
                with self.subTest(kind=kind, card_id=card_id), self.fixture() as (source, *_):
                    baseline = employer_learning.read_dashboard(source, kind, 'overview', RequestFactory().get('/'))
                    card = {'id': card_id, 'title': 'M1', 'moduleId': 'M1', 'actualHours': 12,
                            'activityCount': 67, 'completedActivityCount': 7, 'progress': 10.45}
                    before = deepcopy(card)
                    other = {'id': 'current:M2', 'title': 'M2', 'moduleId': 'M2', 'activityCount': 1,
                             'completedActivityCount': 0, 'progress': 0}
                    with patch('learner_api.my_learning.read_catalogue', return_value={
                        'modules': [card, other], 'freeCourseCards': [], 'assignedModuleIds': ['M1', 'M2']}), \
                         patch.object(employer_performance, 'legacy_assignment_count', return_value=0):
                        actual = employer_learning.read_dashboard(source, kind, 'overview',
                                                                  RequestFactory().get('/?performance=1'))
                    module = next(row for row in actual['modules'] if row['id'] == card_id)
                    self.assertEqual(module['activities'], {'completed': 7, 'total': 67})
                    self.assertEqual(actual['programme'][0]['percent'], 10.45)
                    self.assertEqual(module['activityProgress'], {'completed': 7, 'total': 67, 'percent': 10.45})
                    self.assertEqual(actual['programme'][1], baseline['programme'][1])
                    for field in ('metrics', 'hours', 'reviews', 'attendance'):
                        self.assertEqual(actual[field], baseline[field])
                    self.assertEqual(card, before)

    def test_null_explicit_additive_and_explicitly_empty_assignments_match_both_learner_tabs(self):
        for plan, ids in ((None, []), ([], []),
                          ([{'moduleId': 'M1', 'assignmentMode': 'explicit'}], ['M1']),
                          ([{'moduleId': 'M1'}], ['M1'])):
            with self.subTest(plan=plan), self.fixture(plan=plan) as (source, *_):
                overview = self.compare(source, 'overview')
                training = self.compare(source, 'training')
                self.assertEqual([m['id'] for m in overview['programme']], ['current:' + mid for mid in ids])
                self.assertEqual([m['moduleId'] for m in training['timeline']['modules']], ids)

    def test_unstarted_content_and_duplicate_completion_use_assigned_denominators(self):
        with self.fixture() as (source, *_):
            overview = self.compare(source, 'overview')
            self.assertEqual([m['percent'] for m in overview['programme']], [50, 0])
            self.assertEqual(overview['metrics']['otjh']['actual'], 1)
            self.assertEqual(overview['hours']['months'][0]['completed'], 1)

    def test_imported_catalogue_and_native_content_keep_the_learner_population(self):
        with self.fixture(imported=True) as (source, *_):
            result = self.compare(source, 'overview')
            self.assertEqual(len(result['programme']), 3)
            self.assertEqual(next(m['percent'] for m in result['programme'] if m['id'] == 'legacy:8'), 100)

    def test_null_and_explicit_zero_preserve_official_target_at_programme_boundaries(self):
        for planned in (None, 0, 80):
            for today in (date(2026, 8, 31), date(2026, 9, 1), date(2026, 10, 15), date(2026, 11, 30), date(2026, 12, 1)):
                with self.subTest(planned=planned, today=today), self.fixture(planned=planned, today=today) as (source, *_):
                    with patch.object(schedule, 'plan_planned_hours', wraps=schedule.plan_planned_hours) as fallback:
                        result = self.compare(source, 'overview')
                    fallback.assert_not_called()
                    if planned is None or planned == 0:
                        self.assertIsNone(result['metrics']['otjh']['targetToDate'])

    def test_wrong_profile_or_enrolment_fails_before_reading_learning_facts(self):
        for profile in (None, SimpleNamespace(pk=18, enrolment_id=265), SimpleNamespace(pk=17, enrolment_id=266)):
            for tab in ('overview', 'training'):
                with self.subTest(profile=profile, tab=tab), self.fixture() as (source, *_):
                    with patch.object(identity, 'learner_profile_for_source', return_value=profile), patch.object(canonical, 'entries_for') as entries:
                        with self.assertRaises(ServiceError):
                            employer_learning.read_dashboard(source, 'commercial', tab, RequestFactory().get('/'))
                        entries.assert_not_called()
                self.assertFalse(enabled())

    def test_action_links_are_removed_without_mutating_learner_results(self):
        baseline = {'timeline': {'reviews': [{'meetingLink': 'private', 'status': 'scheduled'}]},
                    'selectedModule': {'sessions': [{'joinUrl': 'private'}], 'actual': 1}, 'bookingUrl': 'private'}
        before = deepcopy(baseline)
        with patch.object(dashboard_tabs, 'read_tab', return_value=baseline):
            result = employer_learning.read_dashboard(object(), 'commercial', 'training', object())
        self.assertEqual(baseline, before)
        self.assertIsNone(result['timeline']['reviews'][0]['meetingLink'])
        self.assertIsNone(result['selectedModule']['sessions'][0]['joinUrl'])
        self.assertEqual(result['selectedModule']['actual'], 1)

    def test_header_schedule_receives_verified_owner_and_learner_perspective(self):
        source = SimpleNamespace(pk=265)
        owner = {'id': 17, 'enrolment_id': 265}
        profile = SimpleNamespace(pk=17, enrolment_id=265, cohort_id=None)
        def read(prepared, *, section):
            self.assertTrue(enabled())
            self.assertIs(prepared._canonical_profile, owner)
            self.assertIs(prepared._case_file_profile, profile)
            self.assertEqual(section, 'overview')
            return {'modules': [{'id': 'imported-module'}], 'sessions': [{'joinUrl': 'private'}]}
        with patch.object(canonical, 'require_profile', return_value=owner), \
                patch.object(employer_learning, 'learner_profile_for_source', return_value=profile) as lookup, \
                patch('learner_api.learning_plan.install_canonical_training_plan_module_ids',
                      side_effect=lambda source, owner: setattr(source, '_canonical_training_plan', [])), \
                patch.object(employer_learning, 'connections', {'enrolment': catalogue_connection()}), \
                patch('curriculum_api.views.cohort_selected_holidays_by_cohort', return_value={}), \
                patch('curriculum_api.catalogue.infrastructure.cohort_calendar_composition.cohort_selected_holidays_by_cohort', return_value={}), \
                patch.object(schedule, 'read_dashboard', side_effect=read):
            result = employer_learning.read_schedule(source, 'overview')
        lookup.assert_called_once_with(source, 265, heal=False)
        self.assertEqual(result['modules'], [{'id': 'imported-module'}])
        self.assertIsNone(result['sessions'][0]['joinUrl'])
        self.assertFalse(enabled())

    def test_employer_filter_excludes_free_courses_without_mutating_learner_data(self):
        baseline = {'modules': [{'id': 'M1'}, {'id': 'FREE'}],
                    'programme': [{'id': 'current:FREE'}, {'id': 'legacy:8'}],
                    'freeCourses': [{'id': 'FREE'}], 'standaloneCourses': [{'id': 'FREE'}]}
        before = deepcopy(baseline)
        rows = [('M1', 'Assigned', False, 'native', None),
                ('FREE', 'Free', True, 'mba-legacy', '8')]
        connection = catalogue_connection(rows)
        with patch.object(employer_learning, 'connections', {'enrolment': connection}):
            result = employer_learning.without_free_courses(baseline)
        self.assertEqual(baseline, before)
        self.assertEqual(result, {'modules': [{'id': 'M1'}], 'programme': [],
                                  'freeCourses': [], 'standaloneCourses': []})
        sql = connection.cursor().execute.call_args.args[0]
        self.assertNotIn('converted_at', sql)
        self.assertNotIn('content_ref', sql)
        self.assertIn("m.source_type = 'free_course'", sql)
        self.assertIn("f.id = 'FREECOURSE-MM-' || m.module_catalogue_id", sql)

    def test_employer_filter_omits_separate_summary_and_unavailable_state(self):
        for summary in (None, {'modules': {'completed': 1, 'total': 3}, 'activities': {'completed': 5, 'total': 10}}):
            baseline = {'modules': [{'id': 'M1'}], 'freeCourses': summary}
            before = deepcopy(baseline)
            with patch.object(employer_learning, 'connections', {'enrolment': catalogue_connection()}):
                self.assertEqual(employer_learning.without_free_courses(baseline), {'modules': [{'id': 'M1'}]})
            self.assertEqual(baseline, before)


class EmployerLearningSecurityTests(SimpleTestCase):
    def setUp(self):
        self.source = SimpleNamespace(pk=265, employer_id=9)
        self.account = SimpleNamespace(role='employer', subject_id=9)
        self.enterContext(patch.dict('os.environ', {'LEARNER_API_REQUIRE_AUTH': '1'}))
        self.enterContext(patch('login.permissions.authenticate_request', side_effect=lambda req: self.account))
        self.enterContext(patch.object(employer_portal, '_employer_or_404', return_value=(SimpleNamespace(pk=9), None)))
        class Missing(Exception):
            pass
        def get(pk):
            if pk != 265:
                raise Missing()
            return self.source
        model = SimpleNamespace(all_learners=SimpleNamespace(get=get), DoesNotExist=Missing)
        self.enterContext(patch.object(employer_portal, 'SOURCE_MODELS', {'commercial': model, 'apprenticeship': model}))

    def response(self, part, employer=9, learner=265, kind='commercial', method='get'):
        request = getattr(RequestFactory(), method)('/employer/')
        if part == 'plan':
            return employer_portal.employer_portal_learner_plan(request, employer_id=employer, kind=kind, learner_id=learner)
        return employer_portal.employer_portal_learner_overview(request, employer_id=employer, kind=kind, learner_id=learner, part=part)

    def test_authenticated_employer_staff_and_both_learner_types(self):
        with patch.object(employer_learning, 'read_dashboard', return_value={}), patch.object(employer_learning, 'read_plan', return_value={}):
            for role in ('employer', 'staff', 'admin'):
                self.account = SimpleNamespace(role=role, subject_id=9)
                for kind in ('commercial', 'apprenticeship'):
                    for part in ('dashboard', 'training', 'plan'):
                        response = self.response(part, kind=kind)
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response['Cache-Control'], 'private, no-store')

    def test_wrong_employer_other_enrolment_and_writes_never_resolve_data(self):
        with patch.object(employer_learning, 'read_dashboard') as read, patch.object(employer_learning, 'read_plan') as plan:
            for part in ('dashboard', 'training', 'plan'):
                for options, status in (({'employer': 10}, 404), ({'learner': 266}, 404), ({'method': 'post'}, 405), ({'kind': 'unknown'}, 404)):
                    self.assertEqual(self.response(part, **options).status_code, status)
                self.source.employer_id = 10
                self.assertEqual(self.response(part).status_code, 403)
                self.source.employer_id = 9
            read.assert_not_called()
            plan.assert_not_called()

    def test_anonymous_and_learner_roles_cannot_read(self):
        for account, status in ((None, 401), (SimpleNamespace(role='learner', subject_id=265), 403)):
            self.account = account
            with patch.object(employer_learning, 'read_dashboard') as read:
                self.assertEqual(self.response('dashboard').status_code, status)
                read.assert_not_called()

    def test_plan_uses_non_healing_identity_and_never_calls_write_capable_helpers(self):
        from . import learner_detail, weekly_learning, mappers
        profile = SimpleNamespace(pk=17, enrolment_id=265)
        content = {'modules': ['M1'], 'week': [], 'components': [], 'retiredQuizComponents': []}
        with ExitStack() as stack:
            forbidden = [stack.enter_context(patch.object(learner_detail, name, side_effect=AssertionError(name)))
                         for name in ('build_learner_detail', 'advance_learner', 'persist_live_otjh_snapshot')]
            stack.enter_context(patch.object(canonical, 'require_profile', return_value={'id': 17}))
            lookup = stack.enter_context(patch.object(employer_learning, 'learner_profile_for_source', return_value=profile))
            stack.enter_context(patch(
                'learner_api.learning_plan.install_canonical_training_plan_module_ids',
                side_effect=lambda source, owner: setattr(source, '_canonical_training_plan', []),
            ))
            stack.enter_context(patch.object(mappers, 'to_learner_detail', return_value={'id': '265'}))
            stack.enter_context(patch.object(weekly_learning, 'build_learning_content_summary', return_value=content))
            stack.enter_context(patch.object(learner_detail, '_annotate_otjh', return_value=([], 0)))
            stack.enter_context(patch.object(learner_detail, '_live_otjh_snapshot', return_value={}))
            stack.enter_context(patch.object(learner_detail, '_apply_live_otjh_snapshot'))
            stack.enter_context(patch.object(employer_learning, 'connections', {'enrolment': catalogue_connection()}))
            response = self.response('plan')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(json.loads(response.content)['modules'], ['M1'])
            lookup.assert_called_once_with(self.source, 265, heal=False)
            for call in forbidden:
                call.assert_not_called()
