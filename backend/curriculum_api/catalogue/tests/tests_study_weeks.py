"""Persisted API regression cases, run only in the verified isolated test DB."""
import copy
from contextlib import ExitStack
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from urllib.parse import parse_qs, urlencode, urlsplit
import importlib
from django.db import connection
from unittest.mock import patch
from curriculum_api.catalogue.tests.parity.composition_test_support import composition_patch
from curriculum_api import views
from curriculum_api.catalogue.tests.study_weeks_fixture import StudyWeeksFixture
from coach_api.tests_support.persisted_fixtures import curriculum_session
from curriculum_api.catalogue.tests.tests_module_weekly_schedule import GraphCalendar, GRAPH_SETTINGS


class StudyWeekGraphCalendar(GraphCalendar):
    """Graph's occurrence identity is mandatory proof before pruning padding."""
    fail_delete = False

    def __init__(self):
        super().__init__()
        # A non-recurring event has no weekday. The base fixture's empty
        # failure marker otherwise rejects a perfectly valid one-session event.
        self.fail_day = None

    def __call__(self, *args, **kwargs):
        if args[0] == 'DELETE' and self.fail_delete:
            raise RuntimeError('Synthetic holiday cleanup failure')
        result = super().__call__(*args, **kwargs)
        for master_id, instances in self.instances.items():
            for instance in instances:
                instance.update(type='occurrence', seriesMasterId=master_id)
        if args[0] == 'GET' and isinstance(result, dict) and isinstance(result.get('value'), list) and getattr(self, 'page_size', None):
            path = args[1]
            skip = int(parse_qs(urlsplit(path).query).get('$skip', ['0'])[0])
            values = result['value']
            result['value'] = values[skip:skip + self.page_size]
            if skip + self.page_size < len(values):
                result['@odata.nextLink'] = 'https://graph.microsoft.com/v1.0/' + path.split('?')[0] + '?' + urlencode({'$skip': skip + self.page_size})
        return result


class StudyWeekPersistenceTests(StudyWeeksFixture):
    def setUp(self):
        super().setUp()
        curriculum_session(self, self.client)
        tree = self.tree_payload()
        tree['cohorts'][0]['groups'][0]['modules'] = []
        self.assertEqual(self.post_json('/curriculum_api/curriculum/programmes/tree/', tree).status_code, 200)

    def create_delivery(self, **extra):
        payload = {'moduleName': 'Synthetic study weeks', 'startDate': '2026-09-10', 'weeks': 3,
                   'scheduleMode': 'custom', 'weekBoundaryMode': 'calendar', 'weekStartsOn': 'Monday',
                   'weeklySchedule': [{'day': day, 'startTime': '09:00', 'endTime': '10:00'} for day in ('Tuesday', 'Thursday')],
                   'calendarPolicy': {'country': 'GB', 'observePublicHolidays': False, 'weekendDays': ['Saturday', 'Sunday'],
                                      'manualHolidays': [{'label': 'Synthetic closure', 'startDate': '2026-09-16', 'endDate': '2026-09-16'}]},
                   'tutor': 'Tutor One', **extra}
        # Supported holiday scheduling uses current canonical definitions.
        # This fixture does not persist private manualHolidays JSON.
        policy = payload.get('calendarPolicy')
        if isinstance(policy, dict):
            policy = dict(policy)
            self.canonical_holidays(policy.pop('manualHolidays', []))
            payload['calendarPolicy'] = policy
        response = self.post_json('/curriculum_api/curriculum/groups/GROUP-DATA-1/modules/', payload)
        self.assertEqual(response.status_code, 200, response.content)
        return views.get_authoring_structure_payload(response.json()['created'][0]['catalogueId'])

    def test_chosen_day_is_not_overwritten_with_first_live_session(self):
        module = self.create_delivery()
        self.assertEqual(module['weekBoundaryMode'], 'calendar')
        self.assertEqual(module['weekStartsOn'], 'Monday')
        self.assertEqual(module['endDate'], '2026-09-27')
        self.assertEqual([len(w['components']) for w in module['weekStructure']], [1, 0, 2])
        self.assertEqual([(w['studyWeekStartDate'], w['studyWeekEndDate']) for w in module['weekStructure']], [
            ('2026-09-10', '2026-09-13'), ('2026-09-14', '2026-09-20'), ('2026-09-21', '2026-09-27')])
        self.assertEqual([h['label'] for h in module['weekStructure'][1]['studyWeekHolidays']], ['Synthetic closure'])
        row = views.authoring_fetch_all(views.AUTHORING_MODULES_TABLE, 'module_catalogue_id = %s', [module['catalogueId']])[0]
        plan = views.module_session_plan_for_weeks(row, 3, holidays=[])
        self.assertEqual([s['date'] for s in plan['sessions']], ['2026-09-10', '2026-09-22', '2026-09-24'])
        self.assertEqual(views.authoring_summary_catalogue_item(views.authoring_catalogue_summaries()[module['catalogueId']])['weekBoundaryMode'], 'calendar')

    def test_holiday_week_keeps_materials_and_refuses_new_manual_live_component(self):
        module = self.create_delivery()
        weeks = copy.deepcopy(module['weekStructure'])
        weeks[1]['components'] = [
            {'id': 'COMP-SYNTHETIC-READING', 'type': 'lesson', 'title': 'Independent reading', 'settings': {}},
            {'id': 'COMP-SYNTHETIC-MANUAL', 'type': 'live-session', 'title': 'Optional workshop',
             'settings': {'sessionDate': '2026-09-17', 'sessionTime': '14:00', 'durationMinutes': 60}},
        ]
        result = self.patch_json(f"/curriculum_api/curriculum/modules/{module['catalogueId']}/", {'weekStructure': weeks})
        self.assertEqual(result.status_code, 200, result.content)
        after = views.get_authoring_structure_payload(module['catalogueId'])
        self.assertEqual(len(after['weekStructure']), 3)
        self.assertEqual([c['title'] for c in after['weekStructure'][1]['components']], ['Independent reading'])
        self.assertEqual(after['weekStartsOn'], 'Monday')
        self.assertEqual(after['endDate'], module['endDate'])

    def test_legacy_and_calendar_holidays_keep_other_content_and_multiple_live_weeks(self):
        for mode in (None, 'calendar'):
            for count in (2, 3, 4):
                with self.subTest(mode=mode, live_per_week=count):
                    days = ('Monday', 'Tuesday', 'Thursday', 'Friday')[:count]
                    module = self.create_delivery(moduleName=f'Synthetic {mode} {count} days', tutor='Unassigned', startDate='2026-09-07', weekBoundaryMode=mode,
                        weeklySchedule=[{'day': day, 'startTime': '09:00', 'endTime': '10:00'} for day in days])
                    before_weeks = copy.deepcopy(module['weekStructure'])
                    self.assertEqual([len(w['components']) for w in before_weeks], [count, 0, count])
                    weeks = copy.deepcopy(before_weeks)
                    weeks[1]['components'] = [
                        {'id': 'COMP-READING-' + module['catalogueId'], 'type': 'reading', 'title': 'Independent reading', 'settings': {}},
                        {'id': 'COMP-QUIZ-' + module['catalogueId'], 'type': 'quiz', 'title': 'Independent quiz', 'settings': {}},
                        {'id': 'COMP-COPIED-LIVE-' + module['catalogueId'], 'type': 'live-session', 'title': 'Copied Live',
                         'settings': {'sessionDate': '2026-09-17', 'teamsOccurrenceId': 'COPIED-OCCURRENCE',
                                      'teamsLiveSessionId': 'COPIED-SERIES', 'teamsSessionNumber': 1}},
                    ]
                    response = self.patch_json(f"/curriculum_api/curriculum/modules/{module['catalogueId']}/", {'weekStructure': weeks})
                    self.assertEqual(response.status_code, 200, response.content)
                    after = views.get_authoring_structure_payload(module['catalogueId'])
                    self.assertEqual([w['id'] for w in after['weekStructure']], [w['id'] for w in before_weeks])
                    self.assertEqual([len(w['components']) for w in after['weekStructure']], [count, 2, count])
                    self.assertEqual([c['type'] for c in after['weekStructure'][1]['components']], ['reading', 'quiz'])
                    for index in (0, 2):
                        self.assertEqual([c['id'] for c in after['weekStructure'][index]['components']],
                                         [c['id'] for c in before_weeks[index]['components']])
                        self.assertEqual([c['settings']['sessionDate'] for c in after['weekStructure'][index]['components']],
                                         [c['settings']['sessionDate'] for c in before_weeks[index]['components']])
                    self.assertEqual(after['endDate'], module['endDate'])
                    reason = views.teams_non_delivery_reason([{'start': datetime(2026, 9, 17, 9, tzinfo=timezone.utc)}],
                                                            module_catalogue_id=module['catalogueId'])
                    self.assertIn('holiday week', reason)

    def test_single_component_creation_cannot_bypass_a_holiday_week(self):
        module = self.create_delivery(weekBoundaryMode=None, startDate='2026-09-07')
        week = module['weekStructure'][1]
        with self.assertRaises(views.ModuleAuthoringValidationError):
            views.save_component_builder_payload({'moduleCatalogueId': module['catalogueId'], 'weekId': week['id'],
                'weekNumber': 2, 'type': 'Live session', 'title': 'Forbidden holiday Live',
                'settings': {'sessionDate': '2026-09-17'}})
        after = views.get_authoring_structure_payload(module['catalogueId'])
        self.assertEqual(after['weekStructure'][1]['components'], [])

    def test_teams_rejects_a_non_holiday_day_inside_a_closed_week_before_graph(self):
        module = self.create_delivery(weekBoundaryMode=None, startDate='2026-09-07')
        payload = {'title': 'Blocked Live', 'moduleCatalogueId': module['catalogueId'],
                   'organizerEmail': 'tutor@example.com', 'attendees': ['learner@example.com'],
                   'startDateTimeUtc': '2026-09-17T09:00:00Z', 'localStartDateTime': '2026-09-17T09:00',
                   'durationMinutes': 60, 'repeat': 'none', 'repeatOccurrences': 1,
                   'scheduledOccurrences': [{'sessionNumber': 1, 'startDateTimeUtc': '2026-09-17T09:00:00Z', 'durationMinutes': 60}]}
        with patch('coach_api.views.microsoft_graph_request', side_effect=AssertionError('Holiday booking must not reach Graph')) as graph, \
                patch('coach_api.views.has_graph_credentials', return_value=True), \
                patch('coach_api.views.get_graph_settings', return_value=GRAPH_SETTINGS):
            response = self.post_json('/curriculum_api/curriculum/teams-meetings/', payload)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()['code'], 'non_delivery_date')
        graph.assert_not_called()

    def test_saving_a_closure_preserves_existing_component_and_recording_ids(self):
        module = self.create_delivery(calendarPolicy={'country': 'GB', 'observePublicHolidays': False, 'manualHolidays': []})
        weeks = copy.deepcopy(module['weekStructure'])
        live = weeks[1]['components'][0]
        live['settings'].update(teamsOccurrenceId='OLD-OCCURRENCE', teamsLiveSessionId='OLD-SERIES',
                                teamsSessionNumber=2, recordingUrl='https://example.invalid/original-recording')
        response = self.patch_json(f"/curriculum_api/curriculum/modules/{module['catalogueId']}/", {'weekStructure': weeks})
        self.assertEqual(response.status_code, 200, response.content)
        before = views.get_authoring_structure_payload(module['catalogueId'])
        with patch('coach_api.views.microsoft_graph_request', side_effect=AssertionError('No changes to historical Microsoft meetings')):
            response = self.patch_json(f"/curriculum_api/curriculum/modules/{module['catalogueId']}/", {'calendarPolicy': {
                'country': 'GB', 'observePublicHolidays': False,
                'manualHolidays': [{'label': 'New closure', 'startDate': '2026-09-16', 'endDate': '2026-09-16'}]}})
        self.assertEqual(response.status_code, 200, response.content)
        after = views.get_authoring_structure_payload(module['catalogueId'])
        self.assertEqual([[c['id'] for c in w['components']] for w in after['weekStructure']],
                         [[c['id'] for c in w['components']] for w in before['weekStructure']])
        saved = after['weekStructure'][1]['components'][0]
        for key in ('teamsOccurrenceId', 'teamsLiveSessionId', 'teamsSessionNumber', 'recordingUrl'):
            self.assertEqual(saved['settings'][key], live['settings'][key])
        self.assertEqual(after['endDate'], before['endDate'])
        moved = copy.deepcopy(after['weekStructure'])
        moved[1]['components'].append(moved[0]['components'].pop())
        response = self.patch_json(f"/curriculum_api/curriculum/modules/{module['catalogueId']}/", {'weekStructure': moved})
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(views.get_authoring_structure_payload(module['catalogueId'])['weekStructure'], after['weekStructure'])

    def saved_history_for_calendar_change(self):
        module = self.create_delivery(calendarPolicy={'country': 'GB', 'observePublicHolidays': False})
        weeks = copy.deepcopy(module['weekStructure'])
        weeks[1]['components'][0]['settings'].update(
            teamsOccurrenceId='HISTORY-OCCURRENCE', teamsLiveSessionId='HISTORY-SERIES',
            teamsSessionNumber=2, recordingUrl='https://example.invalid/history-recording')
        weeks[1]['components'].append({'id': 'HISTORY-READING', 'type': 'lesson',
                                      'title': 'Preserved authored reading', 'settings': {}})
        response = self.patch_json(f"/curriculum_api/curriculum/modules/{module['catalogueId']}/",
                                   {'weekStructure': weeks})
        self.assertEqual(response.status_code, 200, response.content)
        return views.get_authoring_structure_payload(module['catalogueId'])

    def stored_history(self, module_id):
        result = {}
        with connection.cursor() as cursor:
            for table in ('modules', 'weeks', 'components', 'module_calendar_holidays'):
                cursor.execute(f'SELECT to_jsonb(t) FROM curriculum.{table} t WHERE module_catalogue_id=%s ORDER BY to_jsonb(t)::text', [module_id])
                result[table] = cursor.fetchall()
        return result

    def test_canonical_include_preserves_authored_and_historical_identities(self):
        before = self.saved_history_for_calendar_change()
        mid = before['catalogueId']
        with connection.cursor() as cursor:
            cursor.execute("INSERT INTO curriculum.calendar_holidays(id,source_kind,source_record_id,label,start_date,end_date,country_code) VALUES ('STUDY-INCLUDE','local','STUDY-INCLUDE','Canonical holiday','2026-09-16','2026-09-16','GB')")
            cursor.execute("INSERT INTO curriculum.cohort_calendar_holidays(cohort_id,calendar_holiday_id,decision) SELECT cohort_id,'STUDY-INCLUDE','exclude' FROM curriculum.modules WHERE module_catalogue_id=%s", [mid])
        with patch('coach_api.views.microsoft_graph_request', side_effect=AssertionError('Historical meetings must not change')) as graph:
            response = self.patch_json(f'/curriculum_api/curriculum/modules/{mid}/', {
                'expectedRevision': views.module_structure_revision(mid),
                'holidayDecisionScope': ['STUDY-INCLUDE'],
                'holidayDecisions': [{'calendarHolidayId': 'STUDY-INCLUDE', 'decision': 'include'}]})
        self.assertEqual(response.status_code, 200, response.content)
        graph.assert_not_called()
        after = views.get_authoring_structure_payload(mid)
        for key in ('catalogueId', 'startDate', 'endDate', 'weekBoundaryMode', 'weekStartsOn'):
            self.assertEqual(after[key], before[key])
        self.assertEqual([w['id'] for w in after['weekStructure']], [w['id'] for w in before['weekStructure']])
        for old, new in zip(before['weekStructure'], after['weekStructure'], strict=True):
            self.assertEqual(new['components'], old['components'])
            for key in ('studyWeekStartDate', 'studyWeekEndDate'):
                self.assertEqual(new[key], old[key])
        with connection.cursor() as cursor:
            cursor.execute('SELECT calendar_holiday_id,decision FROM curriculum.module_calendar_holidays WHERE module_catalogue_id=%s', [mid])
            self.assertEqual(cursor.fetchall(), [('STUDY-INCLUDE', 'include')])
        self.assertIn('STUDY-INCLUDE', [h['calendarHolidayId'] for h in after['holidayCalendar']['effectiveHolidays']])

    def test_private_closure_rejection_is_atomic_and_preserves_history(self):
        before = self.saved_history_for_calendar_change()
        mid = before['catalogueId']
        stored = self.stored_history(mid)
        changed = copy.deepcopy(before['weekStructure'])
        changed[0]['components'][0]['title'] = 'Must never be saved'
        with patch('coach_api.views.microsoft_graph_request', side_effect=AssertionError('Rejected save must not reach Teams')) as graph:
            response = self.patch_json(f'/curriculum_api/curriculum/modules/{mid}/', {
                'name': 'Must never be saved', 'weekStructure': changed,
                'calendarPolicy': {'country': 'GB', 'observePublicHolidays': False,
                    'manualHolidays': [{'label': 'Deferred private closure', 'startDate': '2026-09-16', 'endDate': '2026-09-16'}]}})
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('calendarPolicy', response.json()['fields'])
        graph.assert_not_called()
        self.assertEqual(self.stored_history(mid), stored)
        self.assertEqual(views.get_authoring_structure_payload(mid), before)

    def test_programme_workspace_edit_retains_the_explicit_week_layout(self):
        module = self.create_delivery()
        compact = views.programme_modules_workspace_payload({'flat': {'modules': [module]}})['flat']['modules'][0]
        self.assertEqual(compact['weekBoundaryMode'], 'calendar')
        self.assertEqual(compact['weekStartsOn'], 'Monday')
        result = self.patch_json(f"/curriculum_api/curriculum/modules/{module['catalogueId']}/", {
            'name': 'Renamed from programme workspace', 'weekStartsOn': compact['weekStartsOn'],
            'weekBoundaryMode': compact['weekBoundaryMode'],
        })
        self.assertEqual(result.status_code, 200, result.content)
        after = views.get_authoring_structure_payload(module['catalogueId'])
        self.assertEqual(after['weekStartsOn'], 'Monday')
        self.assertEqual(after['weekStructure'], module['weekStructure'])

    def test_learner_materials_use_selected_study_windows_even_without_live_sessions(self):
        from learner_api.builder_activity_dates import read_builder_activity_dates
        from learner_api.my_learning import catalogue_module_rows
        module = self.create_delivery()
        weeks = copy.deepcopy(module['weekStructure'])
        for index, week in enumerate(weeks):
            week['components'].append({'id': f'COMP-STUDY-READ-{index}', 'type': 'lesson',
                'title': 'Independent reading', 'settings': {}})
        result = self.patch_json(f"/curriculum_api/curriculum/modules/{module['catalogueId']}/", {'weekStructure': weeks})
        self.assertEqual(result.status_code, 200, result.content)
        metadata = {}
        with connection.cursor() as cursor:
            direct = read_builder_activity_dates(cursor, [module['catalogueId']])
            catalogue_module_rows(cursor, [module['catalogueId']], identity_metadata=metadata)
            # My Learning reuses its catalogue metadata, with components loaded
            # by its existing component reader. Both paths must own the same weeks.
            metadata.pop('schedule_components')
            cursor.execute('SELECT id,module_catalogue_id,week_id,title,type,settings_json FROM curriculum.components WHERE module_catalogue_id=%s', [module['catalogueId']])
            components = cursor.fetchall()
            metadata['schedule_components'] = components
            reused = read_builder_activity_dates(cursor, [module['catalogueId']], resolved_metadata=metadata)
        for index, (start, end) in enumerate((('2026-09-10', '2026-09-13'),
                ('2026-09-14', '2026-09-20'), ('2026-09-21', '2026-09-27'))):
            for dates in (direct, reused):
                placement = dates[f'COMP-STUDY-READ-{index}']
                self.assertEqual(placement['date'], start)
                self.assertEqual((placement['week_start'], placement['week_end']), (start, end))
                self.assertEqual((placement['delivery_week']['start'], placement['delivery_week']['end']), (start, end))

    def test_learner_training_slots_keep_week_identity_across_a_holiday_gap(self):
        from learner_api.training_plan_dashboard import attach_curriculum_slots
        module = self.create_delivery()
        row = {**views.authoring_module_exists(module['catalogueId']), 'id': module['catalogueId']}
        learner_module = {'id': row['id']}
        week_metadata = {(row['id'], index + 1): {'id': week['id'], 'title': week['title'], 'learningOutcomes': []}
                         for index, week in enumerate(module['weekStructure'])}
        attach_curriculum_slots([row], {row['id']: learner_module}, {row['id']: 3}, week_metadata,
                                strict=True)
        slots = learner_module['curriculumSlots']
        self.assertTrue(slots)
        for slot in slots:
            self.assertEqual(slot['weekId'], module['weekStructure'][slot['weekNumber'] - 1]['id'])

    def test_new_group_layout_still_inherits_changed_group_clocks(self):
        group = views.fetch_group_row('GROUP-DATA-1')
        module = self.create_delivery(scheduleMode='group', weeklySchedule=[], weekDays=group.get('session_week_day'), calendarPolicy=None)
        response = self.patch_json('/curriculum_api/curriculum/groups/GROUP-DATA-1/', {'startTime': '13:00', 'endTime': '14:30'})
        self.assertEqual(response.status_code, 200, response.content)
        after = views.get_authoring_structure_payload(module['catalogueId'])
        live = [component for week in after['weekStructure'] for component in week['components'] if component['type'] == 'live-session']
        self.assertTrue(live)
        self.assertTrue(all(component['settings']['sessionTime'] == '13:00' for component in live))
        self.assertTrue(all(component['settings']['durationMinutes'] == 90 for component in live))

    def test_an_entirely_closed_module_does_not_fall_back_to_weekly_live_sessions(self):
        module = self.create_delivery(weeks=1, calendarPolicy={'country': 'GB', 'observePublicHolidays': False,
            'manualHolidays': [{'label': 'Closed', 'startDate': '2026-09-11', 'endDate': '2026-09-11'}]})
        self.assertEqual(len(module['weekStructure']), 1)
        self.assertEqual(module['weekStructure'][0]['components'], [])
        row = views.module_schedule_view(module)
        self.assertEqual(views.module_session_plan_for_weeks(row, 1, holidays=[])['sessions'], [])

    def test_preview_matches_group_creation_and_does_not_call_microsoft(self):
        with patch('coach_api.views.microsoft_graph_request', side_effect=AssertionError('No live Teams call')):
            response = self.post_json('/curriculum_api/curriculum/preview/module-session-plan/', {
                'startDate': '2026-09-10', 'weeksNumber': 3, 'numberOfSessions': 6, 'weekBoundaryMode': 'calendar',
                'weekStartsOn': 'Monday', 'weekDays': 'Tuesday, Thursday', 'scheduleMode': 'group',
                'holidays': [{'label': 'Synthetic closure', 'startDate': '2026-09-16', 'endDate': '2026-09-16'}],
            })
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([s['date'] for s in response.json()['sessions']], ['2026-09-10', '2026-09-22', '2026-09-24'])
        self.assertEqual(len(response.json()['weeks']), 3)

    def test_legacy_module_keeps_first_session_weeks_on_unrelated_save(self):
        module = self.create_delivery(weekBoundaryMode=None, weekStartsOn='Thursday', calendarPolicy=None)
        before = copy.deepcopy(module['weekStructure'])
        result = self.patch_json(f"/curriculum_api/curriculum/modules/{module['catalogueId']}/", {'name': 'Renamed legacy'})
        self.assertEqual(result.status_code, 200, result.content)
        after = views.get_authoring_structure_payload(module['catalogueId'])
        self.assertIsNone(after['weekBoundaryMode'])
        self.assertEqual(after['weekStartsOn'], 'Thursday')
        self.assertEqual(after['weekStructure'], before)

    def test_unassigned_creation_retains_the_choice_for_later_placement(self):
        response = self.post_json('/curriculum_api/curriculum/modules/', {
            'moduleType': 'authoring', 'title': 'Unassigned synthetic study weeks', 'weeks': 3,
            'weekBoundaryMode': 'calendar', 'weekStartsOn': 'Sunday',
        })
        self.assertEqual(response.status_code, 201, response.content)
        after = views.get_authoring_structure_payload(response.json()['moduleCatalogueId'])
        self.assertEqual(after['weekBoundaryMode'], 'calendar')
        self.assertEqual(after['weekStartsOn'], 'Sunday')

    def test_migration_refreshes_existing_read_views_and_preserves_legacy_rows(self):
        from curriculum_api.catalogue.tests.tests_free_course_native_storage import prepare_native_authoring_fixture
        from curriculum_api.catalogue.infrastructure import free_course_native_schema as schema
        from curriculum_api.catalogue.infrastructure.free_course_contract import COLUMNS
        from curriculum_api import learning_storage
        legacy = self.create_delivery(weekBoundaryMode=None, weekStartsOn='Thursday', calendarPolicy=None)
        self.addCleanup(learning_storage.reset)
        prepare_native_authoring_fixture()
        previous_contract = {**COLUMNS, 'modules': COLUMNS['modules'][:-1]}
        with patch.object(schema, 'COLUMNS', previous_contract):
            schema.prepare(connection)
        with connection.cursor() as cursor:
            cursor.execute('ALTER TABLE curriculum.modules DROP COLUMN week_boundary_mode')
            cursor.execute('SELECT to_jsonb(m) FROM curriculum.modules m ORDER BY module_catalogue_id')
            before = cursor.fetchall()
        migration = importlib.import_module('curriculum_api.migrations.0091_module_week_boundary_mode')
        migration.add_week_boundary_mode(None, SimpleNamespace(connection=connection))
        migration.add_week_boundary_mode(None, SimpleNamespace(connection=connection))
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_jsonb(m) - 'week_boundary_mode' FROM curriculum.modules m ORDER BY module_catalogue_id")
            self.assertEqual(cursor.fetchall(), before)
            cursor.execute('SELECT week_boundary_mode FROM curriculum.learning_courses WHERE module_catalogue_id=%s', [legacy['catalogueId']])
            self.assertEqual(cursor.fetchone(), (None,))
        fresh = self.create_delivery(moduleName='New layout after migration', tutor='')
        with connection.cursor() as cursor:
            cursor.execute('SELECT week_boundary_mode FROM curriculum.learning_courses WHERE module_catalogue_id=%s', [fresh['catalogueId']])
            self.assertEqual(cursor.fetchone(), ('calendar',))

    def test_existing_legacy_module_cannot_be_silently_converted(self):
        module = self.create_delivery(weekBoundaryMode=None, weekStartsOn='Thursday', calendarPolicy=None)
        before = copy.deepcopy(module)
        response = self.patch_json(f"/curriculum_api/curriculum/modules/{module['catalogueId']}/", {
            'weekBoundaryMode': 'calendar', 'weekStartsOn': 'Monday',
        })
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(views.get_authoring_structure_payload(module['catalogueId']), before)

    def test_invalid_study_week_requests_are_reported_before_writing(self):
        response = self.post_json('/curriculum_api/curriculum/preview/module-session-plan/', {
            'weekBoundaryMode': 'calendar', 'weekStartsOn': 'Monday', 'startDate': '2026-09-10',
            'weekDays': 'Thursday', 'weeksNumber': 10**9,
        })
        self.assertEqual(response.status_code, 400, response.content)
        module = self.create_delivery()
        before = copy.deepcopy(module)
        for end in ('2026-09-13', '2026-10-01'):
            response = self.patch_json(f"/curriculum_api/curriculum/modules/{module['catalogueId']}/", {'endDate': end})
            self.assertEqual(response.status_code, 400, response.content)
            self.assertEqual(views.get_authoring_structure_payload(module['catalogueId']), before)

    def assert_teams_holiday_gap(self, series_mode, fail_first_cleanup=False):
        module = self.create_delivery(weeks=4, startDate='2027-03-01', calendarPolicy={
            'country': 'GB', 'observePublicHolidays': False,
            'manualHolidays': [{'label': 'Synthetic closure', 'startDate': '2027-03-10', 'endDate': '2027-03-10'}],
        })
        row = views.module_schedule_view(module)
        plan = views.module_session_plan_for_weeks(row, 4, holidays=[])
        dates = [session['date'] for session in plan['sessions']]
        self.assertEqual(dates, ['2027-03-02', '2027-03-04', '2027-03-16', '2027-03-18', '2027-03-23', '2027-03-25'])
        graph = StudyWeekGraphCalendar()
        graph.fail_delete = fail_first_cleanup
        payload = {'title': 'Synthetic study weeks', 'moduleCatalogueId': module['catalogueId'],
                   'organizerEmail': 'tutor@example.com', 'attendees': ['learner@example.com'],
                   'startDateTimeUtc': dates[0] + 'T09:00:00Z', 'localStartDateTime': dates[0] + 'T09:00',
                   'durationMinutes': 60, 'repeat': 'weekly', 'repeatOccurrences': len(dates), 'seriesMode': series_mode,
                   'scheduledOccurrences': [{'sessionNumber': index + 1, 'startDateTimeUtc': day + 'T09:00:00Z', 'durationMinutes': 60} for index, day in enumerate(dates)]}
        with ExitStack() as stack:
            clock = stack.enter_context(patch('curriculum_api.study_week_teams.datetime'))
            clock.now.return_value = datetime(2026, 11, 16, tzinfo=timezone.utc)
            for target, kwargs in (
                ('coach_api.views.microsoft_graph_request', {'side_effect': graph}),
                ('coach_api.views.has_graph_credentials', {'return_value': True}),
                ('coach_api.views.get_graph_settings', {'return_value': GRAPH_SETTINGS}),
                ('curriculum_api.views.apply_teams_meeting_options', {'side_effect': lambda organizer, join_url, **kw: (True, {'id': 'meeting-' + join_url.rsplit('/', 1)[-1]}, [])}),
            ):
                stack.enter_context(composition_patch(target, **kwargs))
            response = self.post_json('/curriculum_api/curriculum/teams-meetings/', payload)
            if fail_first_cleanup:
                self.assertEqual(response.status_code, 502, response.content)
                self.assertTrue(all(not event.get('attendees') for event in graph.events.values()))
                live_id = response.json()['liveSessionId']
                masters_before_retry = len(graph.posts)
                graph.fail_delete = False
                response = self.patch_json(f'/curriculum_api/curriculum/teams-meetings/{live_id}/schedule/', payload)
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(len(graph.posts), masters_before_retry)
            else:
                self.assertEqual(response.status_code, 201, response.content)
            meeting = response.json()['meeting']
            occurrences = views.authoring_fetch_all(views.LIVE_SESSION_OCCURRENCES_TABLE, 'live_session_id = %s', [meeting['liveSessionId']], 'session_number')
            self.assertEqual([item['scheduled_start'].date().isoformat() for item in occurrences], dates)
            self.assertEqual(sorted(item['start']['dateTime'][:10] for group in graph.instances.values() for item in group), dates)
            masters = len(graph.posts)
            response = self.patch_json(f"/curriculum_api/curriculum/teams-meetings/{meeting['liveSessionId']}/schedule/", payload)
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(len(graph.posts), masters)
            self.assertEqual(sorted(item['start']['dateTime'][:10] for group in graph.instances.values() for item in group), dates)
            after = views.get_authoring_structure_payload(module['catalogueId'])
            self.assertEqual(after['weekStructure'][1]['components'], [])

    def test_mock_teams_create_and_update_keep_the_holiday_week_out_of_per_day_series(self):
        self.assert_teams_holiday_gap('per_day')

    def test_mock_teams_create_and_update_keep_the_holiday_week_out_of_a_shared_series(self):
        self.assert_teams_holiday_gap('auto')

    def test_per_day_cleanup_failure_keeps_invitations_pending_and_retries_same_masters(self):
        self.assert_teams_holiday_gap('per_day', fail_first_cleanup=True)

    def test_shared_cleanup_failure_keeps_invitations_pending_and_retries_same_master(self):
        self.assert_teams_holiday_gap('auto', fail_first_cleanup=True)

    def test_one_to_seven_days_one_two_and_sixteen_weeks_keep_every_link_on_create_and_update(self):
        """Business matrix, including112 sessions and the March DST transition."""
        from curriculum_api.weekly_schedule import WEEKDAYS
        graph = StudyWeekGraphCalendar()
        first_snapshot = None
        with ExitStack() as stack:
            clock = stack.enter_context(patch('curriculum_api.study_week_teams.datetime'))
            clock.now.return_value = datetime(2026, 11, 16, tzinfo=timezone.utc)
            for target, kwargs in (
                ('coach_api.views.microsoft_graph_request', {'side_effect': graph}),
                ('coach_api.views.has_graph_credentials', {'return_value': True}),
                ('coach_api.views.get_graph_settings', {'return_value': GRAPH_SETTINGS}),
                ('curriculum_api.views.apply_teams_meeting_options', {'side_effect': lambda owner, url, **kw: (True, {'id': 'meeting-' + url.rsplit('/', 1)[-1]}, [])}),
            ):
                stack.enter_context(composition_patch(target, **kwargs))
            for weeks in (1, 2, 16):
                for count in range(1, 8):
                    for mode in ('auto', 'per_day'):
                        with self.subTest(weeks=weeks, days=count, mode=mode):
                            module = self.create_delivery(moduleName=f'Synthetic matrix {weeks}-{count}-{mode}', tutor='',
                                weeks=weeks, startDate='2027-03-01',
                                weeklySchedule=[{'day': day, 'startTime': '09:00', 'endTime': '10:00'} for day in WEEKDAYS[:count]],
                                calendarPolicy={'country': 'SA', 'observePublicHolidays': False, 'weekendDays': [], 'manualHolidays': []})
                            expected = [(datetime(2027, 3, 1, 9, tzinfo=ZoneInfo('Europe/London')) + timedelta(days=offset)).astimezone(timezone.utc)
                                        for offset in range(weeks * 7) if offset % 7 < count]
                            self.assertEqual(sum(len(week['components']) for week in module['weekStructure']), len(expected))
                            payload = {'title': module['title'], 'moduleCatalogueId': module['catalogueId'],
                                'organizerEmail': 'tutor@example.com', 'attendees': ['learner@example.com'],
                                'startDateTimeUtc': expected[0].isoformat(), 'localStartDateTime': '2027-03-01T09:00',
                                'scheduleTimeZone': 'Europe/London', 'durationMinutes': 60,
                                'repeat': 'weekly', 'repeatOccurrences': len(expected), 'seriesMode': mode,
                                'scheduledOccurrences': [{'sessionNumber': index + 1, 'startDateTimeUtc': at.isoformat(), 'durationMinutes': 60}
                                                         for index, at in enumerate(expected)]}
                            before_masters = set(graph.events)
                            graph.page_size = 5 if weeks == 16 and count == 2 else None
                            created = self.post_json('/curriculum_api/curriculum/teams-meetings/', payload)
                            self.assertEqual(created.status_code, 201, created.content)
                            live_id = created.json()['meeting']['liveSessionId']
                            masters = set(graph.events) - before_masters
                            self.assertEqual(len(masters), count if mode == 'per_day' else 1)
                            rows = views.authoring_fetch_all(views.LIVE_SESSION_OCCURRENCES_TABLE, 'live_session_id=%s', [live_id], 'session_number')
                            self.assertEqual([row['scheduled_start'].replace(tzinfo=timezone.utc) if row['scheduled_start'].tzinfo is None
                                              else row['scheduled_start'].astimezone(timezone.utc) for row in rows], expected)
                            links = [(row['graph_event_id'], row['join_url']) for row in rows]
                            self.assertEqual(len({url for _, url in links}), len(masters))
                            provider_starts = []
                            for master in masters:
                                for item in graph.instances.get(master, [graph.events[master]]):
                                    raw = datetime.fromisoformat(item['start']['dateTime'])
                                    if raw.tzinfo is None:
                                        zone = 'Europe/London' if item['start']['timeZone'] == 'GMT Standard Time' else item['start']['timeZone']
                                        raw = raw.replace(tzinfo=ZoneInfo(zone))
                                    provider_starts.append(raw.astimezone(timezone.utc))
                            self.assertEqual(sorted(provider_starts), expected)
                            posts = len(graph.posts)
                            updated = self.patch_json(f'/curriculum_api/curriculum/teams-meetings/{live_id}/schedule/', payload)
                            self.assertEqual(updated.status_code, 200, updated.content)
                            self.assertEqual(len(graph.posts), posts)
                            after = views.authoring_fetch_all(views.LIVE_SESSION_OCCURRENCES_TABLE, 'live_session_id=%s', [live_id], 'session_number')
                            self.assertEqual([(row['graph_event_id'], row['join_url']) for row in after], links)
                            if weeks == 16 and count == 7 and mode == 'auto':
                                artifacts = self.client.get(f'/curriculum_api/curriculum/teams-meetings/{live_id}/artifacts/')
                                self.assertEqual(artifacts.status_code, 200, artifacts.content)
                                self.assertEqual(artifacts.json()['series']['reviewSessionLimit'], 112)
                            if first_snapshot is None:
                                first_snapshot = live_id, links
            if first_snapshot:
                rows = views.authoring_fetch_all(views.LIVE_SESSION_OCCURRENCES_TABLE, 'live_session_id=%s', [first_snapshot[0]], 'session_number')
                self.assertEqual([(row['graph_event_id'], row['join_url']) for row in rows], first_snapshot[1])

    def test_closed_single_week_cannot_create_an_automatic_empty_teams_series(self):
        module = self.create_delivery(startDate='2027-03-01', weeks=1, calendarPolicy={
            'country': 'GB', 'observePublicHolidays': False, 'manualHolidays': [
                {'label': 'Closed week', 'startDate': '2027-03-03', 'endDate': '2027-03-03'}]})
        self.assertEqual(module['weekStructure'][0]['components'], [])
        with patch('coach_api.views.microsoft_graph_request') as graph, \
                patch('coach_api.views.has_graph_credentials', return_value=True), \
                patch('coach_api.views.get_graph_settings', return_value=GRAPH_SETTINGS):
            result = self.post_json('/curriculum_api/curriculum/teams-meetings/', {
                'title': 'No automatic sessions', 'moduleCatalogueId': module['catalogueId'],
                'organizerEmail': 'tutor@example.com', 'startDateTimeUtc': '2027-03-01T09:00:00Z',
                'localStartDateTime': '2027-03-01T09:00', 'repeat': 'weekly', 'scheduledOccurrences': []})
        self.assertEqual(result.status_code, 400, result.content)
        graph.assert_not_called()
        self.assertEqual(views.get_authoring_structure_payload(module['catalogueId'])['weekStructure'], module['weekStructure'])

    def test_saturday_teaching_requires_an_explicit_calendar_override_and_keeps_its_link(self):
        graph = StudyWeekGraphCalendar()
        with ExitStack() as stack:
            for target, kwargs in (
                ('coach_api.views.microsoft_graph_request', {'side_effect': graph}),
                ('coach_api.views.has_graph_credentials', {'return_value': True}),
                ('coach_api.views.get_graph_settings', {'return_value': GRAPH_SETTINGS}),
                ('curriculum_api.views.apply_teams_meeting_options', {'side_effect': lambda owner, url, **kw: (True, {'id': 'meeting-' + url.rsplit('/', 1)[-1]}, [])}),
            ):
                stack.enter_context(composition_patch(target, **kwargs))
            for policy, expected in ((None, 400), ({'country': 'GB', 'observePublicHolidays': False,
                    'weekendDays': ['Sunday'], 'manualHolidays': []}, 201)):
                with self.subTest(policy=policy):
                    module = self.create_delivery(moduleName='Saturday override' if policy else 'Saturday default',
                        startDate='2027-03-06', weeks=1, tutor='', calendarPolicy=policy,
                        weeklySchedule=[{'day': 'Saturday', 'startTime': '09:00', 'endTime': '10:00'}])
                    payload = {'moduleCatalogueId': module['catalogueId'], 'title': 'Saturday workshop',
                        'organizerEmail': 'tutor@example.com', 'attendees': ['learner@example.com'],
                        'localStartDateTime': '2027-03-06T09:00', 'startDateTimeUtc': '2027-03-06T09:00:00Z',
                        'durationMinutes': 60, 'repeat': 'none', 'repeatOccurrences': 1,
                        'scheduledOccurrences': [{'sessionNumber': 1, 'startDateTimeUtc': '2027-03-06T09:00:00Z', 'durationMinutes': 60}]}
                    posts = len(graph.posts)
                    created = self.post_json('/curriculum_api/curriculum/teams-meetings/', payload)
                    self.assertEqual(created.status_code, expected, created.content)
                    if expected == 400:
                        self.assertEqual(len(graph.posts), posts)
                    else:
                        live_id = created.json()['meeting']['liveSessionId']
                        link = created.json()['meeting']['joinUrl']
                        updated = self.patch_json(f'/curriculum_api/curriculum/teams-meetings/{live_id}/schedule/', payload)
                        self.assertEqual(updated.status_code, 200, updated.content)
                        self.assertEqual(updated.json()['meeting']['joinUrl'], link)
                        self.assertEqual(len(graph.posts), posts + 1)
