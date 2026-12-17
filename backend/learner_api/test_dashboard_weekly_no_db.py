"""Dashboard regression tests: canonical reads mocked; database access forbidden."""
import json
import sqlite3
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from django.db import DatabaseError
from django.test import RequestFactory, SimpleTestCase
from . import dashboard_weekly as weekly, training_plan_dashboard as schedule, learner_detail


class RecordedKsbMappingTests(SimpleTestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.create_function('btrim', 1, lambda value: value.strip() if value is not None else None)
        self.db.executescript('''
            ATTACH DATABASE ':memory:' AS Learner;
            ATTACH DATABASE ':memory:' AS curriculum;
            CREATE TABLE Learner.learner_progress_entries (
                id INTEGER,learner_id INTEGER,component_ref TEXT,curriculum_component_ref TEXT,deleted_at TEXT,
                free_course_ref TEXT,free_component_ref TEXT);
            CREATE TABLE Learner.learners (id INTEGER,programme_id TEXT,standard_ref TEXT,standard_version TEXT);
            CREATE TABLE curriculum.programmes (programme_id TEXT,standard_ref TEXT,standard_version TEXT);
            CREATE TABLE curriculum.ksb_standard_versions (standard_ref TEXT,standard_version TEXT);
            CREATE TABLE curriculum.ksb_standard_definitions (
                id INTEGER,ksb_code TEXT,ksb_description TEXT,standard_ref TEXT,standard_version TEXT);
            CREATE TABLE Learner.ksb_learner_progress (
                progress_id INTEGER,position INTEGER,ksb_code TEXT,standard_ksb_id INTEGER,
                is_excluded BOOLEAN DEFAULT false,mapping_status TEXT DEFAULT 'verified',
                classification TEXT,weight INTEGER,weight_class TEXT,source_type TEXT,source_id TEXT,
                legacy_definition_snapshot TEXT,exclusion_reason TEXT,exclusion_metadata TEXT);
            INSERT INTO curriculum.programmes VALUES ('P','S','1');
            INSERT INTO curriculum.ksb_standard_versions VALUES ('S','1'),('S','2'),('OTHER','1');
            INSERT INTO Learner.learners VALUES (17,'P',NULL,NULL),(18,'P','S','1');
            INSERT INTO Learner.learner_progress_entries
                (id,learner_id,component_ref,curriculum_component_ref,deleted_at) VALUES
                (1,17,'C1',NULL,NULL),(2,18,'C1',NULL,NULL),(3,17,'C1',NULL,'deleted'),
                (4,17,'OLD','C2',NULL),(5,17,'UNASSIGNED',NULL,NULL),(6,17,'C1','',NULL);
        ''')
        # The production eligibility subquery runs unchanged, including exact
        # registered standard/version, verified status and inline exclusions.
        codes = [' K1 ', 'S2', 'k1', '', None, 'B9', 'K9', 'S3', 'B1', 'K8', 'K7']
        self.db.executemany('INSERT INTO curriculum.ksb_standard_definitions VALUES (?,?,NULL,?,?)',
                            [(index, code, 'S', '1') for index, code in enumerate(codes, 1)])
        links = [(1,0,1),(1,1,2),(1,2,3),(1,3,4),(1,4,5),(2,0,6),(3,0,7),
                 (4,0,8),(5,0,9),(6,0,10),(6,1,11)]
        self.db.executemany('''INSERT INTO Learner.ksb_learner_progress
            (progress_id,position,ksb_code,standard_ksb_id,is_excluded) VALUES (?,?,?,?,?)''',
            [(progress, position, codes[definition-1], definition, definition == 10)
             for progress, position, definition in links])
        self.db.executescript('''
            INSERT INTO curriculum.ksb_standard_definitions VALUES
                (20,'K20',NULL,'S','2'),(21,'K21',NULL,'OTHER','1'),(22,'K22',NULL,'S','1');
            INSERT INTO Learner.ksb_learner_progress
                (progress_id,position,ksb_code,standard_ksb_id,mapping_status) VALUES
                (1,20,'K20',20,'verified'),(1,21,'K21',21,'verified'),(1,22,'K22',22,'pending');
        ''')

    def query(self, sql, params):
        # Execute the production filters/joins against isolated synthetic data.
        self.last_sql = sql
        sql = sql.replace('=ANY(%s)', ' IN (' + ','.join('?' for _ in params[1]) + ')').replace('%s', '?')
        return [dict(row) for row in self.db.execute(sql, [params[0], *params[1]])]

    def read(self, owner, components):
        with patch.object(weekly.canonical_learning, 'query', side_effect=self.query), \
             patch.object(weekly, 'official_progress_relation', wraps=weekly.official_progress_relation) as official:
            result = weekly.recorded_ksbs({'id': owner}, components)
        official.assert_called_once_with(progress_relation='canonical')
        self.assertIn('WITH canonical AS MATERIALIZED', self.last_sql)
        self.assertNotIn('learner_progress_entries entry', self.last_sql)
        return result

    def test_only_owned_visible_links_appear_without_duplicates_or_excluded_codes(self):
        self.assertEqual(self.read(17, ['C1', 'C2', 'EMPTY']), {'C1': ['K1', 'K7', 'S2'], 'C2': ['S3']})
        self.assertEqual(self.read(18, ['C1', 'C2']), {'C1': ['B9']})

    def test_canonical_component_destination_wins_over_old_reference(self):
        self.assertEqual(self.read(17, ['OLD']), {})
        self.assertEqual(self.read(17, ['C2']), {'C2': ['S3']})

    def test_no_mapping_remains_empty_and_an_empty_week_does_not_query(self):
        self.assertEqual(self.read(17, ['EMPTY']), {})
        with patch.object(weekly.canonical_learning, 'query') as query:
            self.assertEqual(weekly.recorded_ksbs({'id': 17}, []), {})
            query.assert_not_called()

    def test_read_failure_is_not_reported_as_no_mapping(self):
        with patch.object(weekly.canonical_learning, 'query', side_effect=DatabaseError('offline')):
            with self.assertRaises(DatabaseError):
                weekly.recorded_ksbs({'id': 17}, ['C1'])


class DashboardWeeklyTests(SimpleTestCase):
    def test_certificate_read_preserves_core_facts_without_page_enrichment(self):
        source = SimpleNamespace(pk=265, _canonical_training_plan=[])
        selected = {'weekId': 'M1:9', 'summary': {'otjhHours': .25},
                    'activities': [{'id': 'C1', 'status': 'completed', 'expectedHours': 1}]}
        payload = {'modules': [{'id': 'M1'}], 'weeks': [{'id': 'M1:9', 'weekId': 'W1', 'moduleId': 'M1'}],
                   'selectedWeek': selected}
        with patch.object(weekly.canonical_learning, 'require_profile', return_value={'id': 17}), \
             patch.object(weekly, 'learner_profile_for_source', return_value=SimpleNamespace(pk=17, enrolment_id=265)), \
             patch.object(weekly, 'read_weekly_learning', return_value=payload) as read, \
             patch.object(weekly, '_resolve_from_master') as routing, \
             patch.object(weekly, 'recorded_ksbs') as ksbs, \
             patch.object(weekly, 'reflection_ksbs') as reflection, \
             patch.object(weekly, 'weekly_presentation') as presentation:
            result = weekly.read_dashboard_weekly(source, 265, module_id='M1', physical_week_id='W1',
                home_projection=True, module_navigation=True, prefer_current=False, include_actions=False)
            self.assertIs(result, payload)
            self.assertEqual(read.call_args.kwargs['physical_week_id'], 'W1')
            self.assertFalse(read.call_args.kwargs['include_actions'])
            for enrich in (routing, ksbs, reflection, presentation):
                enrich.assert_not_called()
            for changes in ({'weekId': 'OTHER'}, {'moduleId': 'OTHER'}):
                payload['weeks'][0] = {**payload['weeks'][0], **changes}
                with self.assertRaises(weekly.ServiceError):
                    weekly.read_dashboard_weekly(source, 265, module_id='M1', physical_week_id='W1',
                        home_projection=True, include_actions=False)

    def test_weekly_installs_compact_owned_plan_instead_of_full_orm_tree(self):
        source = SimpleNamespace(pk=285)
        profile = SimpleNamespace(pk=407, enrolment_id=285)
        payload = {'modules': [], 'weeks': [], 'selectedWeek': None}
        with patch.object(weekly.canonical_learning, 'require_profile', return_value={'id': 407}), \
             patch.object(weekly, 'learner_profile_for_source', return_value=profile), \
             patch.object(weekly, 'install_canonical_training_plan_modules',
                          side_effect=lambda selected, _profile: setattr(
                              selected, '_canonical_training_plan', [],
                          )) as compact, \
             patch.object(weekly, 'read_weekly_learning', return_value=payload):
            self.assertIs(weekly.read_dashboard_weekly(source, 285), payload)
        compact.assert_called_once_with(source, profile)

    def test_module_navigation_is_opt_in_and_preserves_manual_selection(self):
        source = SimpleNamespace(pk=265, _canonical_training_plan=[])
        with patch.object(weekly.canonical_learning, 'require_profile', return_value={'id': 17}), \
             patch.object(weekly, 'learner_profile_for_source', return_value=SimpleNamespace(pk=17, enrolment_id=265)), \
             patch.object(weekly, 'read_weekly_learning', return_value={'modules': [], 'weeks': [], 'selectedWeek': None}) as read:
            weekly.read_dashboard_weekly(source, 265, module_id='M1', module_navigation=True, prefer_current=False)
        self.assertEqual(read.call_args.kwargs, {'module_id': 'M1', 'include_weeks': True,
            'include_actions': True, 'module_navigation': True, 'prefer_current': False})

    def test_reflection_choices_are_scoped_and_do_not_promote_drafts_or_pending_work(self):
        records = [
            {'activity_id': 'C1', 'status': 'draft', 'ksb_codes': ['K1', 'K1', ' S2 ']},
            {'activity_id': 'C1', 'status': 'submitted_for_tutor_review', 'ksb_codes': '["B1"]'},
            {'activity_id': 'C1', 'status': 'accepted', 'ksb_codes': ['K3']},
            {'activity_id': 'C2', 'status': 'accepted', 'ksb_codes': ['S4']},
            {'activity_id': 'C2', 'status': 'draft', 'ksb_codes': []},
            {'activity_id': 'C2', 'status': 'draft', 'ksb_codes': 'null'},
        ]
        for kind, profile, enrolment in [('commercial', 17, 265), ('apprenticeship', 18, 266)]:
            with self.subTest(kind=kind), patch.object(weekly.canonical_learning, 'query', return_value=records) as query:
                result = weekly.reflection_ksbs({'id': profile, 'enrolment_id': enrolment, 'learner_type': kind}, ['C1', 'C2'])
            self.assertEqual(result['C1'], [
                {'status': 'draft', 'codes': ['K1', 'S2']},
                {'status': 'submitted_for_tutor_review', 'codes': ['B1']},
                {'status': 'accepted', 'codes': ['K3']},
            ])
            self.assertEqual(result['C2'], [{'status': 'accepted', 'codes': ['S4']}])
            sql, params = query.call_args.args
            self.assertIn('learner_id=%s AND learner_kind=%s AND activity_id=ANY(%s)', sql)
            self.assertIn(weekly.VISIBLE_SUBMISSION_SQL, sql)
            self.assertEqual(params, [profile, kind, ['C1', 'C2']])

    def test_empty_week_does_not_read_reflections_and_failures_remain_visible(self):
        with patch.object(weekly.canonical_learning, 'query', side_effect=DatabaseError('offline')) as query:
            self.assertEqual(weekly.reflection_ksbs({}, []), {})
            query.assert_not_called()
            with self.assertRaises(DatabaseError):
                weekly.reflection_ksbs({'id': 17, 'enrolment_id': 265, 'learner_type': 'commercial'}, ['C1'])

    def test_selected_quiz_metadata_and_question_availability_are_reused(self):
        component = ('Q1', 'W1', 'M1', 'quiz', 'Quiz', '', {}, None, 0, None, False, None, False)
        baseline_cursor = MagicMock()
        baseline_cursor.fetchall.side_effect = [[('M1', 'Module')], [('W1', 'M1', 'Week 1', 1, 0)],
                                               [component], [('Q1', 9)], [(9, 'Quiz', 4, 10, 'mins')], []]
        baseline_connection = MagicMock()
        baseline_connection.cursor.return_value.__enter__.return_value = baseline_cursor
        with patch.object(learner_detail, 'connections', {'enrolment': baseline_connection}), \
             patch.object(learner_detail, 'read_sql', side_effect=lambda statement, *args: statement):
            _, _, baseline = learner_detail._resolve_from_master([], [], [], assigned_modules=[{'moduleId': 'M1'}],
                compact=True, strict=True, live_session_ids=False, week_ids=['W1'])
        self.assertEqual(baseline_cursor.execute.call_count, 6)
        cursor = MagicMock()
        cursor.fetchall.return_value = [component]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        metadata = {'module_titles': {'M1': 'Module'}, 'weeks': [('W1', 'M1', 'Week 1', 1, 0)],
                    'quiz_links': {'Q1': 9}, 'quiz_meta': {9: {'quizId': 9, 'title': 'Quiz', 'questions': 4, 'duration': 10, 'timeUnit': 'mins'}}}
        with patch.object(learner_detail, 'connections', {'enrolment': connection}), \
             patch.object(learner_detail, 'read_sql', side_effect=lambda statement, *args: statement):
            _, _, components = learner_detail._resolve_from_master([], [], [], assigned_modules=[{'moduleId': 'M1'}],
                compact=True, strict=True, live_session_ids=False, week_ids=['W1'], resolved_metadata=metadata, routing_only=True)
        self.assertEqual(cursor.execute.call_count, 1)
        self.assertTrue(weekly._weekly_component(components[0])['contentAvailable'])
        self.assertEqual(components[0]['quizMeta']['quizId'], 9)
        self.assertEqual(weekly._weekly_component(components[0]), weekly._weekly_component(baseline[0]))

    def test_request_metadata_reuses_module_week_and_ksb_reads_for_routing(self):
        cursor = MagicMock()
        cursor.fetchall.side_effect = [[('C1', 'W1', 'M1', 'reflection', 'Reflect', '', {}, None, 0, None, False, None, False)], []]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        metadata = {'module_titles': {'M1': 'Module'}, 'weeks': [('W1', 'M1', 'Week 1', 1, 0)]}
        with patch.object(learner_detail, 'connections', {'enrolment': connection}), \
             patch.object(learner_detail, 'read_sql', side_effect=lambda statement, *args: statement):
            _, _, components = learner_detail._resolve_from_master([], [], [], assigned_modules=[{'moduleId': 'M1'}],
                compact=True, strict=True, live_session_ids=False, week_ids=['W1'], resolved_metadata=metadata, routing_only=True)
        self.assertEqual(components[0]['componentId'], 'C1')
        self.assertEqual(cursor.execute.call_count, 2)
        self.assertTrue(cursor.execute.call_args_list[0].args[0].startswith('SELECT id, week_id,'))
        self.assertTrue(cursor.execute.call_args_list[1].args[0].startswith('SELECT link.component_id,'))

    def test_student_delegates_to_canonical_reader_and_sends_only_required_contract(self):
        source = SimpleNamespace(pk=265, _canonical_training_plan=[{'moduleId': 'M1'}])
        profile = SimpleNamespace(pk=17, enrolment_id=265)
        payload = {'weeks': [], 'selectedWeek': None}
        with patch.object(weekly.canonical_learning, 'require_profile', return_value={'id': 17}), \
             patch.object(weekly, 'learner_profile_for_source', return_value=profile) as identity, \
             patch.object(weekly, 'read_weekly_learning', return_value=payload) as read:
            result = weekly.read_dashboard_weekly(source, 265, module_id='M1')
        self.assertIs(result, payload)
        self.assertEqual(set(result), {'weeks', 'selectedWeek'})
        self.assertEqual(read.call_args.kwargs, {'module_id': 'M1', 'include_weeks': True, 'include_actions': True})
        self.assertIs(read.call_args.args[0].profile, profile)
        self.assertTrue(source._canonical_profile['_canonical_plan_only'])
        identity.assert_called_once_with(source, 265, heal=False, fields=('id', 'enrolment_id'))

    def test_week_detail_omits_rail_and_preserves_delivery_slot_identity(self):
        navigation = {'id': 'M1:2', 'moduleId': 'M1', 'kind': 'live-session', 'slotNumber': 2}
        selected = {'weekId': 'M1:2', 'activities': [], 'summary': {}, 'liveSession': None}
        source = SimpleNamespace(pk=265, _canonical_training_plan=[{'moduleId': 'M1'}])
        with patch.object(weekly.canonical_learning, 'require_profile', return_value={'id': 17}), \
             patch.object(weekly, 'learner_profile_for_source', return_value=SimpleNamespace(pk=17, enrolment_id=265)), \
             patch.object(weekly, 'read_weekly_learning', return_value={'modules': [], 'weeks': [navigation], 'selectedWeek': selected}) as read:
            result = weekly.read_dashboard_weekly(source, 265, module_id='M1', week_id='slot:M1:2')
        self.assertEqual(result, {'modules': [], 'weeks': [navigation], 'selectedWeek': selected})
        self.assertEqual(read.call_args.args[1], 'M1:2')
        self.assertFalse(read.call_args.kwargs['include_weeks'])

    def test_routing_loads_only_selected_week_without_attempt_bodies_or_unrelated_quizzes(self):
        navigation = {'id': 'M1:1', 'moduleId': 'M1', 'weekId': 'W1', 'kind': 'live-session', 'slotNumber': 1}
        selected = {'weekId': 'M1:1', 'activities': [{'id': 'C1', 'status': 'not-started', 'expectedHours': 2}], 'summary': {}, 'liveSession': None}
        canonical_module = {'moduleId': 'M1', 'weeks': [
            {'weekId': 'W1', 'components': [{'componentId': 'C1'}]},
        ]}
        source = SimpleNamespace(pk=265, programme='P', _canonical_training_plan=[canonical_module])
        with patch.object(weekly.canonical_learning, 'require_profile', return_value={'id': 17}), \
             patch.object(weekly, 'learner_profile_for_source', return_value=SimpleNamespace(pk=17, enrolment_id=265)), \
             patch.object(weekly, 'read_weekly_learning', return_value={'modules': [], 'weeks': [navigation], 'selectedWeek': selected}), \
             patch.object(weekly, '_resolve_from_master', return_value=([], [], [{'componentId': 'C1', 'type': 'reflection'}])) as routing, \
             patch.object(weekly, '_apply_programme_assignment_template', side_effect=lambda rows, programme: rows), \
             patch.object(weekly, 'reflection_ksbs', return_value={'C1': [{'status': 'draft', 'codes': ['K1']}]}) as selections, \
             patch.object(weekly, 'recorded_ksbs', return_value={'C1': ['S2']}) as recorded, \
             patch.object(weekly, 'weekly_presentation', return_value={'C1': {'sourceContentType': 'point_reading'}}) as presentation:
            result = weekly.read_dashboard_weekly(source, 265, module_id='M1', week_id='slot:M1:1')
        self.assertEqual(routing.call_args.kwargs['week_ids'], ['W1'])
        self.assertEqual(routing.call_args.kwargs['assigned_modules'], [canonical_module])
        self.assertIs(routing.call_args.kwargs['plan_owned_only'], True)
        self.assertEqual(result['selectedWeek']['activities'][0]['expectedHours'], 2)
        self.assertTrue(result['selectedWeek']['activities'][0]['contentAvailable'])
        self.assertEqual(result['selectedWeek']['activities'][0]['reflectionKsbs'], [{'status': 'draft', 'codes': ['K1']}])
        selections.assert_called_once_with({'id': 17}, ['C1'])
        self.assertEqual(result['selectedWeek']['activities'][0]['recordedKsbCodes'], ['S2'])
        recorded.assert_called_once_with({'id': 17}, ['C1'])
        presentation.assert_called_once_with('M1', 'W1', ['C1'])
        self.assertEqual(result['selectedWeek']['activities'][0]['sourceContentType'], 'point_reading')
        self.assertNotIn('components', result)

    def test_repeated_authored_week_slots_have_distinct_request_ids(self):
        slots = [{'slotNumber': n, 'weekId': 'W1', 'type': 'live-session'} for n in (1, 2)]
        self.assertEqual([weekly.slot_id('M1', slot) for slot in slots], ['slot:M1:1', 'slot:M1:2'])

    def test_tab_resolves_shared_live_week_for_access_without_studio_metadata(self):
        from . import live_session_access
        from datetime import datetime, timezone

        module = {'moduleId': 'M1', 'weeks': [{'weekId': 'W1', 'components': [{'componentId': 'C1'}]}]}
        source = SimpleNamespace(pk=265, programme='P', _canonical_training_plan=[module])
        navigation = dict(id='M1:1', moduleId='M1', weekId='W1', kind='live-session', slotNumber=1)
        selected = dict(weekId='M1:1', activities=[dict(id='C1', type='live_session')])
        occurrence = dict(id='O1', live_session_id='S1', module_catalogue_id='SOURCE', session_number=1,
                          scheduled_start=datetime(2099, 1, 6, 9, tzinfo=timezone.utc),
                          scheduled_end=datetime(2099, 1, 6, 10, tzinfo=timezone.utc))

        def resolve(*args, **kwargs):
            row = dict(componentId='C1', moduleId='M1', type='live_session')
            if kwargs['live_session_ids']:
                row.update(teamsLiveSessionId='S1', _liveSessionOccurrenceId='O1')
            return [], [], [row]

        with patch.object(weekly.canonical_learning, 'require_profile', return_value={'id': 17}), \
             patch.object(weekly, 'learner_profile_for_source', return_value=SimpleNamespace(pk=17, enrolment_id=265)), \
             patch.object(weekly, 'read_weekly_learning', return_value={'weeks': [navigation], 'selectedWeek': selected}), \
             patch.object(weekly, '_resolve_from_master', side_effect=resolve), \
             patch.object(live_session_access, '_read', return_value=[occurrence]), \
             patch.object(weekly, 'reflection_ksbs', return_value={}), \
             patch.object(weekly, 'recorded_ksbs', return_value={}), \
             patch.object(weekly, 'weekly_presentation', return_value={}):
            result = weekly.read_dashboard_weekly(source, 265, module_id='M1')
        activity = result['selectedWeek']['activities'][0]
        self.assertEqual(activity['liveSessionAccess']['status'], 'upcoming')
        self.assertFalse(activity['liveSessionAccess']['open'])
        self.assertNotIn('studio', activity)
        self.assertNotIn('_liveSessionOccurrenceId', activity)

    def test_studio_keeps_resolved_occurrence_metadata_without_changing_tab_contract(self):
        from . import live_session_access
        identity = dict(occurrenceId='O4', seriesId='S1', sessionNumber=4, recordingReady=True)
        module = {'moduleId': 'M1', 'weeks': [{'weekId': 'W1', 'components': [{'componentId': 'C1'}]}]}
        for studio in (False, True):
            source = SimpleNamespace(pk=265, programme='P', _canonical_training_plan=[module])
            navigation = dict(id='M1:1', moduleId='M1', weekId='W1', kind='live-session', slotNumber=1)
            selected = dict(weekId='M1:1', activities=[dict(id='C1', expectedHours=2, status='not-started')])
            with self.subTest(studio=studio), \
                    patch.object(weekly.canonical_learning, 'require_profile', return_value={'id': 17}), \
                    patch.object(weekly, 'learner_profile_for_source', return_value=SimpleNamespace(pk=17, enrolment_id=265)), \
                    patch.object(weekly, 'install_canonical_training_plan_module_ids'), \
                    patch.object(weekly, 'install_canonical_training_plan_modules', return_value=[module]), \
                    patch.object(weekly, 'read_weekly_learning', return_value={'weeks': [navigation], 'selectedWeek': selected}), \
                    patch.object(weekly, '_resolve_from_master', return_value=([], [], [{'componentId': 'C1', 'type': 'live_session'}])) as resolve, \
                    patch.object(weekly, '_apply_programme_assignment_template', side_effect=lambda rows, programme: rows), \
                    patch.object(live_session_access, 'annotate_access', return_value=[{'componentId': 'C1', 'type': 'live_session', '_studioLiveSession': identity}]) as access, \
                    patch.object(weekly, 'reflection_ksbs', return_value={}), \
                    patch.object(weekly, 'recorded_ksbs', return_value={}), \
                    patch.object(weekly, 'weekly_presentation', return_value={'C1': {'studio': {'weeklyRole': 'live'}}} if studio else {}):
                result = weekly.read_dashboard_weekly(source, 265, module_id='M1', week_id='slot:M1:1', home_projection=studio)
            self.assertEqual(resolve.call_args.kwargs['live_session_ids'], studio)
            self.assertEqual(resolve.call_args.kwargs['week_ids'], ['W1'])
            self.assertEqual(access.call_args.kwargs, {'include_identity': True} if studio else {})
            activity = result['selectedWeek']['activities'][0]
            self.assertEqual(activity['expectedHours'], 2)
            if studio:
                self.assertEqual(activity['studio'], dict(weeklyRole='live', liveSession=identity))
            else:
                self.assertNotIn('studio', activity)

    def test_invalid_module_or_slot_fails_closed(self):
        with patch.object(weekly.canonical_learning, 'require_profile', return_value={'id': 17}), \
             patch.object(weekly, 'learner_profile_for_source', return_value=SimpleNamespace(pk=17, enrolment_id=265)), \
             patch.object(weekly, 'read_weekly_learning', side_effect=LookupError('missing')) as read:
            for wid, mid in [('slot:M1:1', 'M2'), ('invalid', 'M1'), ('slot:M1:1', 'M1')]:
                with self.assertRaises(weekly.ServiceError) as error:
                    weekly.read_dashboard_weekly(
                        SimpleNamespace(pk=265, _canonical_training_plan=[{'moduleId': 'M1'}]),
                        265, module_id=mid, week_id=wid,
                    )
                self.assertEqual(error.exception.status, 404)
        self.assertEqual(read.call_count, 1)

    def test_selected_week_sql_is_scoped_and_does_not_select_description_bodies(self):
        cursor = MagicMock()
        cursor.fetchall.side_effect = [[('M1', 'Module')], [('W1', 'M1', 'Week 1', 1, 0), ('W2', 'M1', 'Week 2', 2, 1)], []]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch.object(learner_detail, 'connections', {'enrolment': connection}), \
             patch.object(learner_detail, 'read_sql', side_effect=lambda statement, *args: statement):
            learner_detail._resolve_from_master([], [], [], assigned_modules=[{'moduleId': 'M1'}],
                compact=True, expected_otjh=True, live_session_ids=False, strict=True, week_ids=['W1'])
        sql, parameters = cursor.execute.call_args_list[2].args
        self.assertIn('AND week_id = ANY(%s)', sql)
        self.assertEqual(parameters, [['M1'], ['W1']])
        self.assertIn("THEN 'content' ELSE '' END AS description", sql)
        self.assertNotIn('title, description,', sql)
        self.assertNotIn("settings_json::jsonb - 'lessonContent'", sql)
        self.assertNotIn("'componentFiles'", sql)

    def test_duplicate_week_labels_keep_native_quiz_membership(self):
        weeks = [{'module': 'Module', 'moduleId': 'M1', 'week': 'Same title', 'weekId': wid} for wid in ('W1', 'W2')]
        cursor = MagicMock()
        cursor.fetchall.side_effect = [[('M1', 'Module', 'P', 'Programme')],
            [(9, 'W1', 'Quiz', 4, 10, 'mins', 'P', 'Programme', 'Module')], [], [],
            []]  # Independent quiz: no authored component or revision.
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch.object(learner_detail, 'connections', {'enrolment': connection}):
            result_weeks, components = learner_detail._append_week_quizzes(weeks, [],
                assigned_modules=[{'moduleId': 'M1'}], strict=True, native_week_ids=True)
        self.assertEqual([row['weekId'] for row in components], ['W1'])
        self.assertEqual(result_weeks, weeks)
        self.assertEqual(cursor.execute.call_args_list[1].args[1], [['W1', 'W2']])

    def test_mismatched_profile_fails_closed_before_delivery_reads(self):
        for profile in (None, SimpleNamespace(pk=18, enrolment_id=265), SimpleNamespace(pk=17, enrolment_id=266)):
            with patch.object(weekly.canonical_learning, 'require_profile', return_value={'id': 17}), \
                 patch.object(weekly, 'learner_profile_for_source', return_value=profile), \
                 patch.object(weekly, 'read_weekly_learning') as read:
                with self.assertRaises(weekly.ServiceError):
                    weekly.read_dashboard_weekly(SimpleNamespace(pk=265), 265)
                read.assert_not_called()

    def test_dashboard_schedule_skips_reviews_coach_targets_and_module_metadata_lookup(self):
        source = SimpleNamespace(pk=265, email='learner@example.test', _canonical_profile={'id': 17},
                                 _case_file_profile=SimpleNamespace(pk=17), _dashboard_module_ids=['M1'])
        module = {'id': 'M1', 'title': 'Teaching', 'start_date': date(2026, 10, 13), 'end_date': date(2026, 10, 27)}
        week = {'id': 'W1', 'module_catalogue_id': 'M1', 'week_number': 1, 'title': 'Week 1',
                'learning_outcomes': [], 'holiday_note_enabled': False, 'holiday_note': '', 'live_session_count': 1}
        def attach(_rows, by_id, _counts, _weeks, **kwargs):
            self.assertEqual(kwargs, {'strict': True})
            by_id['M1']['curriculumSlots'] = [{'slotNumber': 1, 'weekId': 'W1', 'date': '2026-10-13'}]
        with patch.object(schedule, 'connections', {'enrolment': MagicMock()}), \
             patch.object(schedule, 'rows', side_effect=[[module], [week]]), \
             patch.object(schedule, 'attach_curriculum_slots', side_effect=attach), \
             patch.object(schedule, 'plan_sessions', return_value=[{'id': 'S1', 'attended': True}]), \
             patch.object(schedule, 'plan_reviews', side_effect=AssertionError('review read')), \
             patch.object(schedule, 'current_coach', side_effect=AssertionError('coach read')), \
             patch.object(schedule, 'plan_module_ids', side_effect=AssertionError('duplicate membership read')), \
             patch.object(schedule.canonical_learning, 'targets_for', side_effect=AssertionError('target read')), \
             patch.object(schedule.canonical_learning, 'entries_for', return_value=[]):
            result = schedule.read_dashboard(source, section='weekly', dashboard_tab='weekly')
        self.assertEqual(set(result), {'modules', 'sessions', 'moduleActivityHours'})
        self.assertEqual(result['modules'][0]['curriculumSlots'][0]['weekId'], 'W1')
        self.assertEqual(result['sessions'], [{'id': 'S1', 'attended': True}])
        self.assertNotIn('description', result['modules'][0])

    def test_master_and_quiz_database_failures_propagate_only_in_strict_mode(self):
        connection = MagicMock()
        connection.cursor.side_effect = DatabaseError('offline')
        with patch.object(learner_detail, 'connections', {'enrolment': connection}):
            for reader in (learner_detail._resolve_from_master, learner_detail._append_week_quizzes):
                with self.subTest(reader=reader.__name__):
                    args = ([], [], []) if reader is learner_detail._resolve_from_master else ([], [])
                    with self.assertRaises(DatabaseError):
                        reader(*args, assigned_modules=[{'moduleId': 'M1'}], strict=True)
                    self.assertEqual(reader(*args, assigned_modules=[{'moduleId': 'M1'}]), tuple(args))

    def test_dashboard_endpoint_access_and_failed_read_are_never_empty_success(self):
        model = MagicMock()
        model.DoesNotExist = type('Missing', (Exception,), {})
        cases = [(None, 401), (SimpleNamespace(role='learner', subject_id=266), 404),
                 (SimpleNamespace(role='employer', subject_id=265), 403),
                 (SimpleNamespace(role='learner', subject_id=265), 503),
                 (SimpleNamespace(role='staff', subject_id=9), 503)]
        for kind in ('commercial', 'apprenticeship'):
            for account, expected in cases:
                with self.subTest(kind=kind, status=expected), \
                     patch('login.permissions.authenticate_request', return_value=account), \
                     patch.dict(weekly.SOURCE_MODELS, {kind: model}), \
                     patch.object(weekly, 'read_dashboard_weekly', side_effect=DatabaseError('offline')) as read:
                    request = RequestFactory().get(f'/learner_api/dashboard/{kind}/265/weekly/')
                    request.login_account = account
                    response = weekly.dashboard_weekly(request, kind=kind, pk=265)
                    self.assertEqual(response.status_code, expected)
                    self.assertNotIn('schedule', json.loads(response.content))
                    if expected != 503:
                        read.assert_not_called()
