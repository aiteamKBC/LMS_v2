"""Imported planned-hour policy and shared readers, with no database access."""
from copy import deepcopy
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from .legacy_planned_hours import planned_hours, project_modules, total_hours
from . import dashboard_training as training, my_learning
from .employer_performance import module_learning_metrics


class LegacyPlannedHoursTests(SimpleTestCase):
    def test_mixed_decimal_and_float_totals_keep_numeric_precision_and_contract(self):
        total = total_hours([Decimal('1.10'), 2.25, 3])
        self.assertEqual(total, 6.35)
        self.assertIsInstance(total, float)
        self.assertEqual(total_hours([Decimal('1.10'), Decimal('2.25')]), Decimal('3.35'))
        self.assertIsNone(total_hours([Decimal('1.10'), None, 2.25]))

    def test_cutoff_uses_the_learner_start_including_february_in_the_new_rule(self):
        for programme, multiplier in (
            ('Marketing Executive Level 4', 8), ('Marketing Manager Level 6', 8),
            ('PCP', 9), ('Project Controls Professional Level 6', 9),
        ):
            for start, expected in (
                (date(2025, 10, 1), 60), (date(2026, 1, 31), 60),
                (date(2026, 2, 1), 10 * multiplier),
                (date(2026, 2, 28), 10 * multiplier),
                (date(2026, 3, 1), 10 * multiplier),
                (date(2027, 1, 1), 10 * multiplier),
            ):
                with self.subTest(programme=programme, start=start):
                    module = {'total_otjh': 160.4, 'weeks_number': 10, 'start_date': '2025-01-01'}
                    owner = {'start_date': start, 'programme': programme}
                    self.assertEqual(planned_hours('legacy:8', module, owner), expected)
                    self.assertEqual(module['total_otjh'], 160.4)
                    self.assertEqual(planned_hours('current:M1', module, owner), 160.4)

    def test_before_cutoff_multiplies_weeks_instead_of_authored_hours(self):
        owner = {'start_date': '2026-01-31', 'programme': 'Leadership'}
        module = {'total_otjh': 160.4, 'weeks_number': 20}
        self.assertEqual(planned_hours('legacy:8', module, owner), 120)
        self.assertEqual(module, {'total_otjh': 160.4, 'weeks_number': 20})

    def test_weekly_target_does_not_depend_on_authored_component_hours(self):
        owner = {'start_date': '2026-02-01', 'programme': 'PCP'}
        for hours in (None, 0, 1.25, 160.4):
            with self.subTest(hours=hours):
                self.assertEqual(planned_hours('legacy:8', {
                    'total_otjh': hours, 'weeks_number': 20, 'start_date': '2026-03-01',
                }, owner), 180)

    def test_undated_unplanned_imports_use_six_hours_per_session_for_every_programme(self):
        for subject, source in (('legacy:8', ''), ('current:M1', 'mba-legacy')):
            for programme in ('PCP', 'Marketing', 'Leadership', ''):
                for start in ('2025-05-01', '2026-02-01', None):
                    for hours in (None, 0, '0', ''):
                        with self.subTest(subject=subject, programme=programme, start=start, hours=hours):
                            module = {'total_otjh': hours, 'weeks_number': 20, 'sessions_number': 7,
                                      'source_type': source, 'start_date': None, 'end_date': None}
                            before = deepcopy(module)
                            self.assertEqual(planned_hours(subject, module, {
                                'programme': programme, 'start_date': start,
                            }), 42)
                            self.assertEqual(module, before)

    def test_session_fallback_requires_both_dates_missing_and_no_authored_plan(self):
        owner = {'programme': 'Leadership', 'start_date': '2026-02-01'}
        module = {'total_otjh': 0, 'weeks_number': 20, 'sessions_number': 7}
        for start, end in (('2026-03-01', None), (None, '2026-04-01'),
                           ('2026-03-01', '2026-04-01')):
            with self.subTest(start=start, end=end):
                self.assertEqual(planned_hours('legacy:8', {
                    **module, 'start_date': start, 'end_date': end,
                }, owner), 0)
        self.assertEqual(planned_hours('legacy:8', {**module, 'total_otjh': 25}, owner), 25)
        self.assertEqual(planned_hours('current:M1', module, owner), 0)

    def test_session_fallback_needs_a_known_whole_non_negative_session_count(self):
        for count in (None, -1, 1.5, float('inf'), float('nan'), 'invalid', True):
            with self.subTest(count=count):
                self.assertIsNone(planned_hours('legacy:8', {
                    'total_otjh': 0, 'weeks_number': 20, 'sessions_number': count,
                }, {'start_date': '2026-02-01', 'programme': 'PCP'}))
        for count, expected in ((0, 0), ('0', 0), ('12', 72), (12.0, 72)):
            self.assertEqual(planned_hours('legacy:8', {'sessions_number': count}, {}), expected)

    def test_authored_plan_controls_fallback_even_when_component_hours_are_present(self):
        from .training_plan_dashboard import plan_module

        for authored in (0, None):
            module = plan_module({'id': 'M1', 'source_type': 'mba-legacy',
                'total_otjh': 160.4, 'authored_total_otjh': authored,
                'sessions_number': 7, 'weeks_number': 20})
            self.assertEqual(planned_hours('current:M1', module, {}), 42)
        module = plan_module({'id': 'M1', 'source_type': 'mba-legacy',
            'total_otjh': 160.4, 'authored_total_otjh': 12, 'sessions_number': 7})
        self.assertEqual(planned_hours('current:M1', module, {}), 160.4)

    def test_session_projection_is_repeatable_and_does_not_mutate_shared_modules(self):
        modules = [{'id': 'M1', 'source_type': 'mba-legacy', 'total_otjh': 0,
                    'sessions_number': 7, 'weeks_number': 20},
                   {'id': 'M2', 'total_otjh': 25, 'sessions_number': 7}]
        before = deepcopy(modules)
        for programme in ('PCP', 'Marketing', 'Leadership'):
            owner = {'programme': programme, 'start_date': '2026-02-01'}
            projected = project_modules(modules, owner)
            self.assertEqual([row['total_otjh'] for row in projected], [42, 25])
            self.assertEqual(projected[1], modules[1])
            self.assertEqual(project_modules(projected, owner), projected)
        self.assertEqual(modules, before)

    def test_session_plan_is_shared_by_catalogue_training_detail_and_employer_metrics(self):
        module = {'id': 'M1', 'source_type': 'mba-legacy', 'total_otjh': 0,
                  'sessions_number': 7, 'weeks_number': 20}
        subject = {'id': 'legacy:8', 'title': 'Imported', 'moduleId': 'M1', 'activities': []}
        card = {'id': 'legacy:8', 'source': 'legacy', 'moduleId': 'M1', 'actualHours': 12.5,
                'planModule': {'total_otjh': 0}}
        metadata = {'modules': {'M1': module}, 'current_subjects': [], 'record_ids': []}
        context = ([], [], [], {'components': []}, [], [], set(), set(), {}, metadata, [])
        owner = {'start_date': '2026-02-01', 'programme': 'PCP'}
        for kind in ('commercial', 'apprenticeship'):
            displayed = training.display_modules([subject], {'M1': module}, {}, {}, owner=owner)
            self.assertEqual(displayed[0]['detail']['total_otjh'], 42)
            with patch.object(my_learning, 'load_context', return_value=context), \
                 patch.object(my_learning, 'assemble_cards', side_effect=lambda *a, **kw: ([deepcopy(card)], {})), \
                 patch('learner_api.my_learning_ksbs.read_card_ksb_mappings', return_value={}):
                catalogue = my_learning.read_catalogue(SimpleNamespace(), kind, owner, card_metrics_only=True)
                self.assertEqual(catalogue['modules'][0]['plannedHours'], 42)
                self.assertEqual(catalogue['modules'][0]['planModule']['total_otjh'], 42)
                metrics = module_learning_metrics(SimpleNamespace(), kind, owner, displayed)
                self.assertEqual(metrics['legacy:8']['hoursProgress'], {'actual': 12.5, 'planned': 42})
        with patch.object(training, 'connections', {'enrolment': MagicMock()}), \
             patch.object(training.schedule, 'plan_sessions', return_value=[]), \
             patch.object(training.schedule, '_canonical_module_progress', return_value={}), \
             patch.object(training.schedule, '_canonical_actual_rows', return_value=[]):
            detail = training.selected_detail(SimpleNamespace(email=''), owner, None, [], displayed[0],
                {'M1': module}, {}, facts=([subject], {}), metadata=module)
        self.assertEqual(detail['detail']['total_otjh'], 42)
        self.assertEqual(module['total_otjh'], 0)
        self.assertEqual(card['actualHours'], 12.5)

    def test_session_targets_feed_learning_plan_and_new_documents(self):
        from . import learning_plan, apprenticeship_agreement, training_plan_document

        learner = SimpleNamespace(pk=17, programme='Leadership', start_date='01/05/2026')
        row = {'module_catalogue_id': 'M1', 'title': 'Imported', 'total_otjh': 0,
               'weeks_number': 20, 'sessions_number': 7, 'source_type': 'mba-legacy',
               'start_date': None, 'end_date': None}
        with patch.object(learning_plan, '_rows', return_value=[row]), \
             patch.object(learning_plan, 'placement_ids', return_value={'programme_id': 'LEAD'}):
            self.assertEqual(learning_plan.learner_programme_modules(learner)[0]['hours'], 42)
            with patch.object(learning_plan.LearnerProfile, 'objects') as profiles, \
                    patch.object(learning_plan, 'install_canonical_training_plan_module_ids',
                                 return_value=[{'moduleId': 'M1'}]) as install:
                profiles.using.return_value.filter.return_value.values_list.return_value.__getitem__.return_value = [217]
                for document in (apprenticeship_agreement, training_plan_document):
                    self.assertEqual(document._plan_modules(learner)[0]['hours'], 42)
                self.assertEqual(install.call_count, 2)
                install.assert_called_with(learner, {'id': 217, 'enrolment_id': 17})
        self.assertIn('sessions_number', learning_plan._LIVE_MODULE_SQL)

    def test_programme_total_uses_session_fallback_without_changing_free_course_rules(self):
        from . import training_plan_dashboard as schedule

        modules = [{'total_otjh': 0, 'weeks_number': 20, 'sessions_number': 7,
                    'source_type': 'mba-legacy', 'start_date': None, 'end_date': None},
                   {'total_otjh': 30, 'source_type': ''}, {'total_otjh': 10, 'source_type': 'free_course'}]
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        connection = SimpleNamespace(vendor='sqlite', cursor=lambda: cursor)
        with patch.object(schedule, 'connections', {'enrolment': connection}), \
             patch.object(schedule, 'rows', return_value=modules):
            for kind, expected in (('commercial', 82), ('apprenticeship', 72)):
                source = SimpleNamespace(learner_type=kind)
                self.assertEqual(schedule.plan_planned_hours(source, {}, ids=['M1', 'M2', 'M3']), expected)
        sql = cursor.execute.call_args.args[0]
        for field in ('sessions_number', 'start_date', 'end_date'):
            self.assertIn(field, sql)

    def test_historical_target_metadata_carries_sessions_and_real_dates_to_coach_picker(self):
        from coach_api import overview_modules

        owner = {'id': 17, 'start_date': '2026-02-01', 'programme': 'Leadership'}
        for start, end, target in ((None, None, 42), (date(2026, 3, 1), None, 0),
                                    (None, date(2026, 4, 1), 0)):
            with self.subTest(start=start, end=end):
                cursor = MagicMock()
                cursor.db = SimpleNamespace(vendor='sqlite')
                cursor.__enter__.return_value = cursor
                cursor.description = [(key,) for key in ('id', 'total_otjh', 'weeks_number', 'source_type',
                                                         'sessions_number', 'start_date', 'end_date')]
                cursor.fetchall.side_effect = [[], [('M-old', 0, 20, 'mba-legacy', 7, start, end)]]
                connection = SimpleNamespace(cursor=lambda: cursor)
                context = SimpleNamespace(source=SimpleNamespace(aptem_id='123'))
                with patch.object(overview_modules, 'overview_owner', return_value=owner), \
                     patch.object(overview_modules, 'query', return_value=[{
                         'source_course_ref': '8', 'curriculum_module_ref': 'M-old', 'source_course_title': 'Imported'}]), \
                     patch.object(overview_modules, 'connections', {'enrolment': connection}), \
                     patch('learner_api.planned_module_metadata.connections', {'enrolment': connection}), \
                     patch('learner_api.student_activity_access.student_activity_available', return_value=True), \
                     patch('learner_api.training_plan_dashboard.plan_module_ids', return_value=([], {})):
                    catalogue = overview_modules.read_overview_catalogue(context)
                result = overview_modules.project_overview_index([], catalogue)['modules'][0]
                self.assertEqual(result['total_otjh'], target)
                self.assertEqual(result['start_date'], start.isoformat() if start else None)
                self.assertEqual(result['end_date'], end.isoformat() if end else None)
                self.assertEqual(cursor.execute.call_args.args[1], [['M-old']])
                for field in ('sessions_number', 'start_date', 'end_date'):
                    self.assertIn(field, cursor.execute.call_args.args[0])

    def test_missing_or_invalid_weeks_cannot_be_replaced_with_hours_or_sessions(self):
        owner = {'start_date': '2026-01-31', 'programme': 'Marketing'}
        for weeks in (None, -1, 1.5, float('inf'), float('nan'), 'invalid', True):
            with self.subTest(weeks=weeks):
                self.assertIsNone(planned_hours('legacy:8', {
                    'total_otjh': 160.4, 'weeks_number': weeks, 'sessions_number': 40,
                }, owner))
        self.assertEqual(planned_hours('legacy:8', {
            'weeks_number': 0, 'start_date': '2026-03-01',
        }, owner), 0)

    def test_unknown_metadata_does_not_invent_a_coefficient_or_hours(self):
        for owner in ({}, {'start_date': 'invalid', 'programme': 'Marketing'},
                      {'start_date': '2026-02-01', 'programme': 'Leadership'}):
            with self.subTest(owner=owner):
                self.assertEqual(planned_hours('legacy:8', {'total_otjh': 10}, owner), 10)
        owner = {'start_date': '2026-02-01', 'programme': 'MARKETING'}
        self.assertEqual(planned_hours('legacy:8', {'total_otjh': 160.4, 'weeks_number': 0}, owner), 0)
        self.assertIsNone(planned_hours('legacy:8', {}, owner))

    def test_catalogue_overview_and_employer_share_target_without_multiplying_actual_hours(self):
        for kind in ('commercial', 'apprenticeship'):
            for start, programme, target in (
                ('2026-01-31', 'Marketing', 60), ('2026-02-01', 'Marketing', 80),
                ('2026-02-01', 'PCP', 90),
            ):
                with self.subTest(kind=kind, start=start, programme=programme):
                    owner = {'start_date': start, 'programme': programme}
                    modules = {'M1': {'id': 'M1', 'total_otjh': 160.4, 'weeks_number': 10}}
                    subject = {'id': 'legacy:8', 'title': 'Imported', 'moduleId': 'M1', 'activities': []}
                    displayed = training.display_modules([subject], modules, {}, {}, owner=owner)
                    self.assertEqual(displayed[0]['detail']['total_otjh'], target)
                    card = {'id': 'legacy:8', 'source': 'legacy', 'moduleId': 'M1',
                            'actualHours': 12, 'planModule': None}
                    metadata = {'modules': modules, 'current_subjects': [], 'record_ids': []}
                    context = ([], [], [], {'components': []}, [], [], set(), set(), {}, metadata, [])
                    with patch.object(my_learning, 'load_context', return_value=context), \
                         patch.object(my_learning, 'assemble_cards', side_effect=lambda *a, **kw: ([deepcopy(card)], {})), \
                         patch('learner_api.my_learning_ksbs.read_card_ksb_mappings', return_value={}):
                        source = SimpleNamespace()
                        for _ in range(2):
                            catalogue = my_learning.read_catalogue(source, kind, owner, card_metrics_only=True)
                            self.assertEqual(catalogue['modules'][0]['plannedHours'], target)
                            result = module_learning_metrics(source, kind, owner, displayed)
                            self.assertEqual(result['legacy:8']['hoursProgress'], {'actual': 12, 'planned': target})
                    self.assertEqual(modules['M1']['total_otjh'], 160.4)
                    self.assertEqual(card['actualHours'], 12)
                    self.assertNotIn('plannedHours', card)

    def test_selected_training_detail_uses_raw_metadata_once(self):
        owner = {'start_date': '2026-02-01', 'programme': 'PCP'}
        module = {'id': 'M1', 'total_otjh': 160.4, 'weeks_number': 10}
        subject = {'id': 'legacy:8', 'title': 'Imported', 'moduleId': 'M1', 'activities': []}
        selected = training.display_modules([subject], {'M1': module}, {}, {}, owner=owner)[0]
        with patch.object(training, 'connections', {'enrolment': MagicMock()}), \
             patch.object(training.schedule, 'plan_sessions', return_value=[]), \
             patch.object(training.schedule, '_canonical_module_progress', return_value={}), \
             patch.object(training.schedule, '_canonical_actual_rows', return_value=[]):
            result = training.selected_detail(SimpleNamespace(email=''), owner, None, [], selected,
                {'M1': module}, {}, facts=([subject], {}), metadata=module)
        self.assertEqual(result['detail']['total_otjh'], 90)
        self.assertEqual(module['total_otjh'], 160.4)
        self.assertIsNone(result['actual'])

    def test_catalogue_reads_authored_week_count_separately_from_hours_and_sessions(self):
        cursor = MagicMock()
        module = {'id': 'M1', 'title': 'Imported module', 'total_otjh': 160.4,
                  'weeks_number': 20, 'sessions_number': 40}
        with patch('learner_api.training_plan_dashboard.rows', side_effect=[[module], []]):
            modules = my_learning.catalogue_module_rows(cursor, ['M1'], identity_metadata={})
        self.assertIn('AS weeks_number', cursor.execute.call_args_list[0].args[0])
        self.assertIn('curriculum.weeks', cursor.execute.call_args_list[0].args[0])
        self.assertNotIn('m.weeks_number', cursor.execute.call_args_list[0].args[0])
        self.assertEqual(modules['M1']['weeks_number'], 20)
        self.assertEqual(planned_hours('legacy:8', modules['M1'], {
            'start_date': '2025-05-01', 'programme': 'PCP',
        }), 120)

    def test_catalogue_keeps_stored_target_separate_from_component_hours_for_session_fallback(self):
        cursor = MagicMock()
        module = {'id': 'M1', 'title': 'Imported module', 'total_otjh': 160.4,
                  'authored_total_otjh': 0, 'sessions_number': 7, 'weeks_number': 20,
                  'source_type': 'mba-legacy'}
        with patch('learner_api.training_plan_dashboard.rows', side_effect=[[module], []]):
            modules = my_learning.catalogue_module_rows(cursor, ['M1'], identity_metadata={})
        from curriculum_api.canonical_read_sql import module_expected_otjh_sql
        self.assertIn(module_expected_otjh_sql('m') + ' AS authored_total_otjh', cursor.execute.call_args_list[0].args[0])
        self.assertNotIn('m.total_otjh', cursor.execute.call_args_list[0].args[0])
        self.assertEqual(planned_hours('current:M1', modules['M1'], {}), 42)

    def test_imported_current_module_and_legacy_subject_have_the_same_target(self):
        owner = {'start_date': '2025-05-01', 'programme': 'PCP'}
        module = {'id': 'M1', 'total_otjh': 160.4, 'weeks_number': 20, 'source_type': 'mba-legacy'}
        self.assertEqual(planned_hours('current:M1', module, owner), 120)
        self.assertEqual(planned_hours('legacy:8', module, owner), 120)
        self.assertEqual(planned_hours('current:M1', {**module, 'source_type': ''}, owner), 160.4)
        subjects = [{'id': 'current:M1', 'title': 'Imported', 'moduleId': 'M1', 'activities': []}]
        self.assertEqual(training.display_modules(subjects, {'M1': module}, {}, {}, owner=owner)[0]['detail']['total_otjh'], 120)

    def test_shared_module_projections_are_isolated_between_learners_and_repeat_reads(self):
        modules = [{'id': 'M1', 'total_otjh': 160.4, 'weeks_number': 20, 'source_type': 'mba-legacy'},
                   {'id': 'M2', 'total_otjh': 30, 'weeks_number': 5}]
        before = deepcopy(modules)
        for start, programme, target in [('2025-05-01', 'PCP', 120),
                                         ('2026-02-01', 'PCP', 180),
                                         ('2026-02-01', 'Marketing', 160)]:
            owner = {'start_date': start, 'programme': programme}
            result = project_modules(modules, owner)
            self.assertEqual([row['total_otjh'] for row in result], [target, 30])
            self.assertEqual(project_modules(result, owner), result)
        self.assertEqual(modules, before)
        linked = project_modules([{'id': 'M3', 'total_otjh': 160.4, 'weeks_number': 20}],
                                 {'start_date': '2025-05-01'}, {'legacy:8': {'id': 'M3'}})
        self.assertEqual(linked[0]['total_otjh'], 120)

    def test_current_import_catalogue_and_employer_use_one_target_in_all_metadata(self):
        module = {'id': 'M1', 'total_otjh': 160.4, 'weeks_number': 20, 'source_type': 'mba-legacy'}
        card = {'id': 'current:M1', 'moduleId': 'M1', 'actualHours': 101.52,
                'planModule': {'total_otjh': 160.4}}
        metadata = {'modules': {'M1': module}, 'current_subjects': [], 'record_ids': []}
        context = ([], [], [], {'components': []}, [], [], set(), set(), {}, metadata, [])
        for weeks, target in [(20, 120), (None, None)]:
            with self.subTest(weeks=weeks), \
                 patch.object(my_learning, 'load_context', return_value=context), \
                 patch.object(my_learning, 'assemble_cards', side_effect=lambda *a, **kw: ([deepcopy(card)], {})), \
                 patch('learner_api.my_learning_ksbs.read_card_ksb_mappings', return_value={}):
                module['weeks_number'] = weeks
                owner = {'start_date': '2025-05-01', 'programme': 'PCP'}
                projected = my_learning.read_catalogue(SimpleNamespace(), 'apprenticeship', owner, card_metrics_only=True)['modules'][0]
                self.assertEqual(projected['plannedHours'], target)
                self.assertEqual(projected['planModule']['total_otjh'], target)
                result = module_learning_metrics(SimpleNamespace(), 'apprenticeship', owner,
                    [{'id': 'current:M1', 'detail': {'total_otjh': 160.4}}])
                self.assertEqual(result['current:M1']['hoursProgress'], {'actual': 101.52, 'planned': target})
        self.assertEqual(card['planModule']['total_otjh'], 160.4)

    def test_learning_plan_editor_and_new_document_rows_use_the_same_weekly_target(self):
        from . import learning_plan, apprenticeship_agreement, training_plan_document
        learner = SimpleNamespace(pk=17, programme='PCP', start_date='01/05/2025')
        row = {'module_catalogue_id': 'M1', 'title': 'Imported', 'total_otjh': 160.4,
               'weeks_number': 20, 'source_type': 'mba-legacy'}
        with patch.object(learning_plan, '_rows', return_value=[row]), \
             patch.object(learning_plan, 'placement_ids', return_value={'programme_id': 'PCP'}):
            self.assertEqual(learning_plan.learner_programme_modules(learner)[0]['hours'], 120)
            for document in (apprenticeship_agreement, training_plan_document):
                with patch.object(document, 'canonical_planned_modules',
                                  return_value=[learning_plan._module_payload(row, learning_plan._hours_owner(learner))]):
                    self.assertEqual(document._plan_modules(learner)[0]['hours'], 120)
        self.assertEqual(row['total_otjh'], 160.4)
        unknown = learning_plan._module_payload({**row, 'weeks_number': None}, learning_plan._hours_owner(learner))
        self.assertIsNone(unknown['hours'])
        self.assertIsNone(learning_plan._totals([unknown])['totalHours'])

    def test_owned_historical_cards_resolve_targets_outside_the_current_module_plan(self):
        from curriculum_api.canonical_read_sql import module_expected_otjh_sql
        from curriculum_api.week_visibility import visible_week_sql
        from .module_placement_sql import current_module_sql

        card = {'id': 'legacy:8', 'moduleId': 'M-old', 'actualHours': 12.5, 'planModule': None}
        metadata = {'modules': {}, 'current_subjects': [], 'record_ids': []}
        context = ([], [], [], {'components': []}, [], [], set(), set(), {}, metadata, [])
        cursor = MagicMock()
        cursor.db = SimpleNamespace(vendor='sqlite')
        cursor.__enter__.return_value = cursor
        cursor.description = [(key,) for key in ('id', 'total_otjh', 'weeks_number', 'source_type')]
        connection = SimpleNamespace(cursor=lambda: cursor)
        for start, programme, weeks, target in (
            ('2026-01-31', 'PCP', 13, 78), ('2026-02-01', 'PCP', 13, 117),
            ('2026-02-01', 'Marketing', 13, 104), ('2026-02-01', 'Marketing', None, None),
        ):
            with self.subTest(start=start, programme=programme, weeks=weeks), \
                 patch.object(my_learning, 'load_context', return_value=context), \
                 patch.object(my_learning, 'assemble_cards', side_effect=lambda *a, **kw: ([deepcopy(card)], {})), \
                 patch('learner_api.planned_module_metadata.connections', {'enrolment': connection}), \
                 patch('learner_api.my_learning_ksbs.read_card_ksb_mappings', return_value={}):
                cursor.fetchall.return_value = [('M-old', 160.4, weeks, 'mba-legacy')]
                result = module_learning_metrics(SimpleNamespace(), 'apprenticeship',
                    {'start_date': start, 'programme': programme},
                    [{'id': 'legacy:8', 'moduleId': 'M-old', 'detail': {'total_otjh': 160.4}}])
                self.assertEqual(result['legacy:8']['hoursProgress'], {'actual': 12.5, 'planned': target})
                self.assertEqual(cursor.execute.call_args.args[1], [['M-old']])
                sql = cursor.execute.call_args.args[0]
                self.assertIn(current_module_sql('m'), sql)
                self.assertIn(module_expected_otjh_sql('m'), sql)
                self.assertIn(visible_week_sql('w'), sql)
                self.assertNotIn('deleted_at', sql)
        self.assertEqual(metadata['modules'], {})
        self.assertIsNone(card['planModule'])

    def test_unmapped_historical_card_does_not_read_an_unrelated_module_target(self):
        card = {'id': 'legacy:8', 'actualHours': 12.5, 'planModule': None}
        metadata = {'modules': {}, 'current_subjects': [], 'record_ids': []}
        context = ([], [], [], {'components': []}, [], [], set(), set(), {}, metadata, [])
        with patch.object(my_learning, 'load_context', return_value=context), \
             patch.object(my_learning, 'assemble_cards', return_value=([card], {})), \
             patch.object(my_learning, 'connections', {}), \
             patch('learner_api.my_learning_ksbs.read_card_ksb_mappings', return_value={}):
            result = my_learning.read_catalogue(SimpleNamespace(), 'apprenticeship',
                {'start_date': '2025-01-01'}, card_metrics_only=True)['modules'][0]
        self.assertIsNone(result['plannedHours'])

    def test_programme_fallback_sums_weekly_targets_without_touching_native_or_free_course_rules(self):
        from . import training_plan_dashboard as schedule
        owner = {'start_date': '2025-05-01', 'programme': 'PCP'}
        modules = [{'total_otjh': 160.4, 'weeks_number': 20, 'source_type': 'mba-legacy'},
                   {'total_otjh': 30, 'source_type': ''}, {'total_otjh': 10, 'source_type': 'free_course'}]
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        connection = SimpleNamespace(vendor='sqlite', cursor=lambda: cursor)
        with patch.object(schedule, 'connections', {'enrolment': connection}), \
             patch.object(schedule, 'rows', return_value=modules):
            for kind, expected in [('commercial', 160), ('apprenticeship', 150)]:
                source = SimpleNamespace(learner_type=kind)
                self.assertEqual(schedule.plan_planned_hours(source, owner, ids=['M1', 'M2', 'M3']), expected)
            modules[0]['weeks_number'] = None
            self.assertIsNone(schedule.plan_planned_hours(source, owner, ids=['M1']))

    def test_schedule_readers_share_weekly_and_session_targets_in_all_dashboard_sections(self):
        from . import training_plan_dashboard as schedule
        source = SimpleNamespace(pk=17, email='learner@example.test', _case_file_profile=object(),
            _canonical_profile={'id': 17, 'start_date': '2025-05-01', 'programme': 'PCP'})
        module = {'id': 'M1', 'title': 'Imported', 'total_otjh': 160.4,
                  'weeks_number': 20, 'sessions_number': 40, 'source_type': 'mba-legacy'}
        connection = MagicMock()
        for authored, target in ((160.4, 120), (0, 240), (None, 240)):
            for section in ('learning', 'my-learning', 'weekly', 'overview'):
                row = {**module, 'authored_total_otjh': authored}
                with self.subTest(section=section, authored=authored), \
                     patch.object(schedule, 'connections', {'enrolment': connection}), \
                     patch.object(schedule, 'plan_module_ids', return_value=(['M1'], {})), \
                     patch.object(schedule, 'rows', side_effect=[[row], []]), \
                     patch.object(schedule, 'attach_curriculum_slots'), \
                     patch.object(schedule, 'plan_sessions', return_value=[]), \
                     patch.object(schedule, '_canonical_module_progress', return_value={}), \
                     patch.object(schedule, 'current_coach', return_value={'coach_name': 'Coach', 'coach_email': ''}), \
                     patch.object(schedule, 'coach_phone', return_value=None), \
                     patch.object(schedule, 'plan_reviews', return_value=[]), \
                     patch('learner_api.weekly_hours.module_activity_hours', return_value={}):
                    data = schedule.read_dashboard(source, section=section, records=[], targets={})
                    self.assertEqual(data['modules'][0]['total_otjh'], target)
        self.assertEqual(module['total_otjh'], 160.4)

    def test_coach_module_picker_and_progress_chart_receive_the_legacy_target(self):
        from coach_api import overview_modules
        module = {'id': 'M1', 'title': 'Imported', 'start_date': None, 'end_date': None,
                  'total_otjh': 160.4, 'weeks_number': 20, 'sessions_number': 40}
        owner = {'id': 17, 'start_date': '2025-05-01', 'programme': 'PCP'}
        context = SimpleNamespace(source=SimpleNamespace(aptem_id='123'))
        with patch.object(overview_modules, 'overview_owner', return_value=owner), \
             patch.object(overview_modules, 'query', return_value=[{
                 'source_course_ref': '8', 'curriculum_module_ref': 'M1', 'source_course_title': 'Imported',
             }]), \
             patch.object(overview_modules, 'connections', {'enrolment': MagicMock()}), \
             patch('learner_api.student_activity_access.student_activity_available', return_value=True), \
             patch('learner_api.training_plan_dashboard.plan_module_ids', return_value=(['M1'], {})), \
             patch('learner_api.training_plan_dashboard.rows', return_value=[deepcopy(module)]):
            catalogue = overview_modules.read_overview_catalogue(context)
        self.assertEqual(catalogue['allowed'], {'legacy:8'})
        index = overview_modules.project_overview_index([], catalogue)
        self.assertEqual(index['modules'][0]['total_otjh'], 120)
        self.assertEqual(module['total_otjh'], 160.4)

    def test_owned_historical_target_is_shared_by_overview_and_training_without_native_assignment(self):
        from .planned_module_metadata import with_legacy_targets

        subject = {'id': 'legacy:8', 'title': 'Imported', 'activities': []}
        cursor = MagicMock()
        cursor.db = SimpleNamespace(vendor='sqlite')
        cursor.__enter__.return_value = cursor
        cursor.description = [(key,) for key in ('id', 'total_otjh', 'weeks_number', 'source_type')]
        cursor.fetchall.return_value = [('M-old', 160.4, 20, 'mba-legacy')]
        modules = {}
        links = {'legacy:8': {'id': 'M-old'}}
        with patch('learner_api.planned_module_metadata.connections',
                   {'enrolment': SimpleNamespace(cursor=lambda: cursor)}):
            targets = with_legacy_targets([subject], modules, links=links)
        result = training.display_modules([subject], targets, links, {},
            owner={'start_date': '2026-02-01', 'programme': 'PCP'})[0]
        self.assertEqual(result['detail']['total_otjh'], 180)
        self.assertEqual(result['moduleId'], 'M-old')
        self.assertEqual(modules, {})
        self.assertEqual(cursor.execute.call_args.args[1], [['M-old']])

    def test_deleted_or_unmapped_historical_target_stays_unknown(self):
        from .planned_module_metadata import with_legacy_targets
        from .module_placement_sql import current_module_sql
        from curriculum_api.canonical_read_sql import module_expected_otjh_sql
        from curriculum_api.week_visibility import visible_week_sql

        cursor = MagicMock()
        cursor.db = SimpleNamespace(vendor='sqlite')
        cursor.__enter__.return_value = cursor
        cursor.description = [(key,) for key in ('id', 'total_otjh', 'weeks_number', 'source_type')]
        cursor.fetchall.return_value = []
        subjects = [{'id': 'legacy:8', 'moduleId': 'deleted-module'},
                    {'id': 'legacy:9'}, {'id': 'current:not-owned-legacy', 'moduleId': 'native'}]
        with patch('learner_api.planned_module_metadata.connections',
                   {'enrolment': SimpleNamespace(cursor=lambda: cursor)}):
            self.assertEqual(with_legacy_targets(subjects, {}), {})
        self.assertEqual(cursor.execute.call_args.args[1], [['deleted-module']])
        sql = cursor.execute.call_args.args[0]
        self.assertIn(current_module_sql('m'), sql)
        self.assertIn(module_expected_otjh_sql('m'), sql)
        self.assertIn(visible_week_sql('w'), sql)
        for removed in ('m.deleted_at', 'm.deleted_via_parent', 'm.total_otjh',
                        'w.deleted_at', 'w.deleted_via_parent'):
            self.assertNotIn(removed, sql)

    def test_coach_picker_includes_the_target_of_an_owned_historical_course_outside_native_plan(self):
        from coach_api import overview_modules

        owner = {'id': 17, 'start_date': '2026-02-01', 'programme': 'Marketing'}
        cursor = MagicMock()
        cursor.db = SimpleNamespace(vendor='sqlite')
        cursor.__enter__.return_value = cursor
        cursor.description = [(key,) for key in ('id', 'total_otjh', 'weeks_number', 'source_type')]
        cursor.fetchall.side_effect = [[], [('M-old', 160.4, 20, 'mba-legacy')]]
        connection = SimpleNamespace(cursor=lambda: cursor)
        context = SimpleNamespace(source=SimpleNamespace(aptem_id='123'))
        with patch.object(overview_modules, 'overview_owner', return_value=owner), \
             patch.object(overview_modules, 'query', return_value=[{
                 'source_course_ref': '8', 'curriculum_module_ref': 'M-old', 'source_course_title': 'Imported'}]), \
             patch.object(overview_modules, 'connections', {'enrolment': connection}), \
             patch('learner_api.planned_module_metadata.connections', {'enrolment': connection}), \
             patch('learner_api.student_activity_access.student_activity_available', return_value=True), \
             patch('learner_api.training_plan_dashboard.plan_module_ids', return_value=([], {})):
            catalogue = overview_modules.read_overview_catalogue(context)
        self.assertEqual(catalogue['allowed'], {'legacy:8'})
        result = overview_modules.project_overview_index([], catalogue)['modules'][0]
        self.assertEqual(result['total_otjh'], 160)
        self.assertIsNone(result['start_date'])
