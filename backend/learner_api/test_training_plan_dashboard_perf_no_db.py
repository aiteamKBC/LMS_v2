"""Training-plan dashboard: one weeks statement, unchanged payload, safe caching.

No database: the enrolment cursor is a fake that records every statement and
answers with synthetic rows, and the cache is the test LocMem cache.
"""
from contextlib import ExitStack
from copy import copy
from datetime import date
import json
import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.db import DatabaseError
from django.http import HttpResponse, QueryDict
from django.test import RequestFactory, SimpleTestCase

from . import response_cache, training_plan_dashboard as tpd

MODULE_COLUMNS = (
    'id', 'title', 'description', 'start_date', 'end_date', 'tutor_name', 'coach_name',
    'programme_name', 'cohort_name', 'group_name', 'total_otjh', 'weeks_number', 'sessions_number',
    'cohort_id', 'schedule_mode', 'week_starts_on', 'week_boundary_mode', 'weekly_schedule',
    'session_holidays', 'session_overrides', 'calendar_policy',
    'session_week_day', 'session_start_time', 'session_end_time',
)
WEEK_COLUMNS = ('id', 'module_catalogue_id', 'week_number', 'title', 'learning_outcomes',
                'holiday_note_enabled', 'holiday_note', 'live_session_count')

# The my-learning join as it stood before this change (bd2d0542b), verbatim
# apart from the visibility predicate, which comes from the shared helper.
PREVIOUS_MY_LEARNING_JOIN = '''LEFT JOIN (
                    SELECT c.module_catalogue_id,c.week_id,count(*) AS live_session_count
                    FROM curriculum.components c WHERE c.module_catalogue_id=ANY(%s)
                      AND lower(replace(coalesce(c.type,''),'-','_'))='live_session'
                      AND {visible}
                    GROUP BY c.module_catalogue_id,c.week_id
                ) live_counts ON live_counts.module_catalogue_id=w.module_catalogue_id
                    AND live_counts.week_id=w.id'''


def module_row(module_id, title, **extra):
    row = dict.fromkeys(MODULE_COLUMNS)
    row.update(id=module_id, title=title, description=f'{title} description',
               start_date=date(2026, 9, 7), end_date=date(2026, 12, 14), tutor_name='Tutor',
               coach_name='Coach', programme_name='Programme', cohort_name='Cohort', group_name='Group',
               total_otjh=40, weeks_number=12, sessions_number=10, cohort_id='cohort-1',
               session_week_day='Monday', session_start_time='10:00', session_end_time='12:00')
    row.update(extra)
    return row


def week_row(week_id, module_id, number, title, outcomes=(), live=0, note_enabled=False, note=''):
    return {'id': week_id, 'module_catalogue_id': module_id, 'week_number': number, 'title': title,
            'learning_outcomes': list(outcomes), 'holiday_note_enabled': note_enabled,
            'holiday_note': note, 'live_session_count': live}


class StopRead(Exception):
    """Raised by the fake cursor once the statement under test has been seen."""


class FakeCursor:
    def __init__(self, modules, weeks, stop_after_weeks=False):
        self.modules, self.weeks, self.stop_after_weeks = modules, weeks, stop_after_weeks
        self.statements = []
        self.description, self._rows = None, []

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        # Canonical module totals contain a weeks subquery. Select the outer
        # statement first so it cannot be mistaken for the weekly result set.
        if 'FROM curriculum.modules m LEFT JOIN curriculum.groups g' in sql:
            columns, found = MODULE_COLUMNS, self.modules
        elif 'FROM curriculum.weeks w' in sql:
            columns, found = WEEK_COLUMNS, self.weeks
        else:
            raise AssertionError(f'unexpected statement: {sql[:80]}')
        self.description = [(name,) for name in columns]
        self._rows = [tuple(row[name] for name in columns) for row in found]
        if self.stop_after_weeks and columns is WEEK_COLUMNS:
            raise StopRead()

    def fetchall(self):
        return list(self._rows)


def fake_plan(row, count, holidays=None):
    """A deterministic stand-in for the curriculum scheduler's slot spine."""
    if row.get('week_boundary_mode') == 'calendar':
        slots = [{'slotNumber': 1, 'date': '2026-09-07', 'day': 'Monday', 'type': 'live-session',
                  'sessionNumber': 1, 'weekNumber': 1, 'holidays': [{'label': 'Inset day'}]}]
    else:
        slots = [
            {'slotNumber': 1, 'date': '2026-09-07', 'day': 'Monday', 'type': 'live-session',
             'sessionNumber': 1, 'weekNumber': 1, 'holidays': []},
            {'slotNumber': 2, 'date': '2026-10-26', 'day': 'Monday', 'type': 'reading-week',
             'sessionNumber': None, 'weekNumber': 2, 'holidays': [{'label': 'Half term'}]},
            {'slotNumber': 3, 'date': '2026-11-02', 'day': 'Monday', 'type': 'live-session',
             'sessionNumber': 2, 'weekNumber': 3, 'holidays': [{'label': 'Bank holiday'}]},
        ]
    return {'slots': slots, 'finalEndDate': '2026-12-21', 'originalEndDate': '2026-12-14'}


class ScheduleFixture:
    """Patches what read_dashboard reaches outside this module."""

    def __init__(self, modules, weeks, stop_after_weeks=False):
        self.cursor = FakeCursor(modules, weeks, stop_after_weeks)
        self.ids = [row['id'] for row in modules]
        self.stack = ExitStack()

    def __enter__(self):
        connection = SimpleNamespace(cursor=lambda: self.cursor, vendor='sqlite', alias='enrolment')
        stack = self.stack
        stack.enter_context(patch.object(tpd, 'connections', {'enrolment': connection}))
        stack.enter_context(patch.object(tpd, 'plan_module_ids', return_value=(self.ids, {'current:M1': {'id': 'M1', 'title': 'Alpha'}})))
        stack.enter_context(patch.object(tpd.canonical_learning, 'entries_for', return_value=[]))
        stack.enter_context(patch.object(tpd.canonical_learning, 'targets_for', return_value={}))
        stack.enter_context(patch('curriculum_api.delivery_calendar.module_stored_session_count', side_effect=lambda row, count: count))
        stack.enter_context(patch('curriculum_api.delivery_calendar.module_session_plan_for_count', side_effect=fake_plan))
        stack.enter_context(patch('curriculum_api.delivery_calendar.module_session_plan_for_weeks', side_effect=fake_plan))
        stack.enter_context(patch('learner_api.weekly_calendar.prepare_weekly_calendars', side_effect=lambda rows: rows))
        return self

    def __exit__(self, *exc):
        return self.stack.__exit__(*exc)

    def weeks_statement(self):
        found = [item for item in self.cursor.statements if item[0].lstrip().startswith('SELECT w.id,')]
        assert len(found) == 1, found
        return found[0]


def learner_source():
    # A profile already on the source, as the Case File supplies it, so no
    # section looks one up in the database.
    return SimpleNamespace(pk=125, id=125, email='learner@example.test',
                           _canonical_profile={'id': 90, 'enrolment_id': 125}, _canonical_training_plan=[],
                           _case_file_profile=SimpleNamespace(lifecycle_status='active'))


def synthetic_rows():
    modules = [module_row('M1', 'Alpha'), module_row('M2', 'Beta', week_boundary_mode='calendar')]
    weeks = [
        week_row('W0', 'M1', 0, 'Welcome, module guide and assessment resources', live=1),
        week_row('W1', 'M1', 1, 'Week 1: Basics', ['Know A', 'Know B'], live=2),
        week_row('W2', 'M1', 2, 'Week 2', ['Know B', 'Know C'], live=1, note_enabled=True, note='Half term week'),
        # A second authored week at number 2: counted and aggregated, but the
        # first one at that number keeps the slot (display order wins).
        week_row('W2b', 'M1', 2, 'Week 2 (old copy)', ['Old'], live=5),
        week_row('W3', 'M2', 1, 'Intro to Beta', live=0, note_enabled=False, note='draft note'),
    ]
    return modules, weeks


class WeeksStatementTests(SimpleTestCase):
    """The weeks statement no longer runs a component count per week."""

    def test_learning_counts_live_sessions_once_for_the_whole_module_set(self):
        modules, weeks = synthetic_rows()
        with ScheduleFixture(modules, weeks) as fixture:
            tpd.read_dashboard(learner_source(), section='learning')
        sql, params = fixture.weeks_statement()
        self.assertIn(tpd.LIVE_SESSION_COUNTS_JOIN, sql)
        self.assertIn(tpd.LIVE_SESSION_COUNT_COLUMN, sql)
        self.assertIn('GROUP BY c.module_catalogue_id,c.week_id', sql)
        # The old correlated form compared each component with the outer week.
        self.assertNotIn('WHERE c.week_id=w.id', sql)
        self.assertNotIn('(SELECT count(*)', sql)
        self.assertEqual(params, [['M1', 'M2'], ['M1', 'M2']])

    def test_every_section_that_needs_the_count_uses_the_same_statement(self):
        modules, weeks = synthetic_rows()
        seen = {}
        for section in (None, 'overview', 'weekly', 'learning', 'my-learning'):
            with self.subTest(section=section), ScheduleFixture(modules, weeks, stop_after_weeks=True) as fixture:
                with self.assertRaises(StopRead):
                    tpd.read_dashboard(learner_source(), section=section)
                sql, params = fixture.weeks_statement()
                self.assertIn(tpd.LIVE_SESSION_COUNTS_JOIN, sql)
                self.assertEqual(params, [['M1', 'M2'], ['M1', 'M2']])
                # Only the rich/compact column choice may differ between sections.
                seen[section] = sql.replace('w.learning_outcomes', "'[]'::jsonb AS learning_outcomes")
        self.assertEqual(len(set(seen.values())), 1)

    def test_compact_monthly_still_reads_no_count(self):
        modules, weeks = synthetic_rows()
        with ScheduleFixture(modules, weeks, stop_after_weeks=True) as fixture:
            with self.assertRaises(StopRead):
                tpd.read_dashboard(learner_source(), compact_monthly=True)
        sql, params = fixture.weeks_statement()
        self.assertIn('0 AS live_session_count', sql)
        self.assertNotIn('live_counts', sql)
        self.assertEqual(params, [['M1', 'M2']])

    def test_my_learning_join_is_unchanged(self):
        from curriculum_api.week_visibility import visible_child_sql
        self.assertEqual(tpd.LIVE_SESSION_COUNTS_JOIN,
                         PREVIOUS_MY_LEARNING_JOIN.format(visible=visible_child_sql('c')))

    def test_statement_count_does_not_grow_with_modules_or_weeks(self):
        counts = []
        for module_count, week_count in ((2, 3), (25, 40)):
            modules = [module_row(f'M{i}', f'Module {i:02d}') for i in range(module_count)]
            weeks = [week_row(f'W{i}-{n}', f'M{i}', n, f'Week {n}', live=1)
                     for i in range(module_count) for n in range(1, week_count + 1)]
            with ScheduleFixture(modules, weeks) as fixture:
                payload = tpd.read_dashboard(learner_source(), section='learning')
            self.assertEqual(len(payload['modules']), module_count)
            counts.append(len(fixture.cursor.statements))
        # One modules statement and one weeks statement, however big the plan.
        self.assertEqual(counts, [2, 2])


class LearningPayloadTests(SimpleTestCase):
    """The section=learning payload a learner receives, field for field."""

    def test_payload_is_unchanged(self):
        modules, weeks = synthetic_rows()
        with ScheduleFixture(modules, weeks):
            payload = tpd.read_dashboard(learner_source(), section='learning')
        self.assertEqual(set(payload), {'modules', 'moduleLinks', 'generatedAt'})
        self.assertEqual(payload['moduleLinks'], {'current:M1': {'id': 'M1', 'title': 'Alpha'}})
        common = {'tutor_name': 'Tutor', 'coach_name': 'Coach', 'programme_name': 'Programme',
                  'cohort_name': 'Cohort', 'group_name': 'Group', 'source_type': '',
                  'session_week_day': 'Monday',
                  'session_start_time': '10:00', 'session_end_time': '12:00',
                  'start_date': '2026-09-07', 'end_date': '2026-12-14',
                  'total_otjh': 40.0, 'weeks_number': 12.0, 'sessions_number': 10.0,
                  'effectiveEndDate': '2026-12-21', 'originalEndDate': '2026-12-14'}
        self.assertEqual(payload['modules'], [
            {'id': 'M1', 'title': 'Alpha', 'description': 'Alpha description', **common,
             # 2 + 1 + 5 authored live sessions; the welcome week is not teaching.
             'educational_session_count': 8,
             'learning_outcomes': ['Know A', 'Know B', 'Know C', 'Old'],
             'curriculumSlots': [
                 {'slotNumber': 1, 'date': '2026-09-07', 'day': 'Monday', 'type': 'live-session',
                  'sessionNumber': 1, 'weekNumber': 1, 'holidays': [],
                  'weekId': 'W1', 'weekTitle': 'Week 1: Basics', 'learningOutcomes': ['Know A', 'Know B']},
                 {'slotNumber': 2, 'date': '2026-10-26', 'day': 'Monday', 'type': 'reading-week',
                  'sessionNumber': None, 'weekNumber': 2, 'holidays': [{'label': 'Half term'}]},
                 {'slotNumber': 3, 'date': '2026-11-02', 'day': 'Monday', 'type': 'live-session',
                  'sessionNumber': 2, 'weekNumber': 3, 'holidays': [{'label': 'Bank holiday'}],
                  'weekId': 'W2', 'weekTitle': 'Week 2', 'learningOutcomes': ['Know B', 'Know C'],
                  'holidayNote': 'Half term week'},
             ]},
            {'id': 'M2', 'title': 'Beta', 'description': 'Beta description', **common,
             'educational_session_count': 0, 'learning_outcomes': [],
             'curriculumSlots': [
                 # Study weeks match on the calendar week; an unpublished note stays private.
                 {'slotNumber': 1, 'date': '2026-09-07', 'day': 'Monday', 'type': 'live-session',
                  'sessionNumber': 1, 'weekNumber': 1, 'holidays': [{'label': 'Inset day'}],
                  'weekId': 'W3', 'weekTitle': 'Intro to Beta', 'learningOutcomes': []},
             ]},
        ])

    def test_count_comes_from_the_joined_column(self):
        modules, weeks = synthetic_rows()
        weeks[1]['live_session_count'] = None  # LEFT JOIN miss is coalesced to 0 in SQL
        with ScheduleFixture(modules, weeks):
            payload = tpd.read_dashboard(learner_source(), section='learning')
        self.assertEqual(payload['modules'][0]['educational_session_count'], 6)


def cache_layer():
    """The response-cache wrapper inside the view's decorator stack."""
    func = tpd.training_plan_dashboard
    while func is not None:
        if func.__code__.co_filename.endswith('response_cache.py'):
            return func
        func = getattr(func, '__wrapped__', None)
    raise AssertionError('the view has no response-cache layer')


class FakeModel:
    class DoesNotExist(Exception):
        pass

    all_learners = MagicMock()


class ResponseCacheTests(SimpleTestCase):
    path = '/learner_api/training-plan-dashboard/commercial/125/'

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.env = ExitStack()
        self.addCleanup(self.env.close)
        self.env.enter_context(patch.dict(os.environ))
        for name in ('LEARNER_RESPONSE_CACHE_SECONDS', 'TRAINING_PLAN_LEARNING_CACHE_SECONDS'):
            os.environ.pop(name, None)
        FakeModel.all_learners = MagicMock()
        FakeModel.all_learners.only.return_value.get.side_effect = lambda pk: learner_source()
        self.env.enter_context(patch.dict(tpd.SOURCE_MODELS, {'commercial': FakeModel}))
        self.env.enter_context(patch.object(tpd.canonical_learning, 'require_profile', return_value={'id': 90, 'enrolment_id': 125}))
        self.epoch = self.env.enter_context(patch('curriculum_api.views.shared_curriculum_epoch', return_value=41))
        # training_plan_dashboard reads the epoch from its owning module; share the one mock.
        self.env.enter_context(patch('curriculum_api.catalogue.infrastructure.cache_composition.shared_curriculum_epoch', new=self.epoch))
        self.builds = []

        def build(source, section=None):
            self.builds.append(section)
            return {'section': section, 'build': len(self.builds)}
        self.read = self.env.enter_context(patch.object(tpd, 'read_dashboard', side_effect=build))
        self.view = cache_layer()

    def get(self, section='learning', account=(9, 'learner')):
        request = RequestFactory().get(self.path, {'section': section} if section else {})
        request.login_account = SimpleNamespace(pk=account[0], role=account[1])
        return self.view(request, kind='commercial', pk=125)

    def test_access_checks_run_before_the_cache(self):
        files, func = [], tpd.training_plan_dashboard
        while func is not None:
            files.append(func.__code__.co_filename.replace('\\', '/').rsplit('/', 2)[-2:])
            func = getattr(func, '__wrapped__', None)
        order = [name for _, name in files]
        self.assertLess(order.index('permissions.py'), order.index('response_cache.py'))
        self.assertLess(order.index('journal_sources.py'), order.index('response_cache.py'))
        self.assertEqual(order[-1], 'training_plan_dashboard.py')

    def test_learning_is_built_once_and_then_served_from_the_cache(self):
        first, second = self.get(), self.get()
        self.assertEqual(self.builds, ['learning'])
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.content, first.content)
        self.assertEqual(json.loads(second.content), {'section': 'learning', 'build': 1})
        self.assertEqual(second['X-Learner-Cache'], 'hit')
        self.assertEqual(second['Cache-Control'], 'private, no-store')
        self.assertEqual(second['Content-Type'], first['Content-Type'])

    def test_learning_lifetime_defaults_to_two_minutes_and_is_configurable(self):
        request = RequestFactory().get(self.path, {'section': 'learning'})
        self.assertEqual(tpd.response_cache_seconds(request), 120)
        os.environ['TRAINING_PLAN_LEARNING_CACHE_SECONDS'] = '300'
        self.assertEqual(tpd.response_cache_seconds(request), 300)
        os.environ['TRAINING_PLAN_LEARNING_CACHE_SECONDS'] = 'not-a-number'
        self.assertEqual(tpd.response_cache_seconds(request), 0)
        with patch.object(response_cache.cache, 'set', wraps=response_cache.cache.set) as stored:
            os.environ['TRAINING_PLAN_LEARNING_CACHE_SECONDS'] = '300'
            self.get()
        self.assertEqual(stored.call_args.kwargs['timeout'], 300)

    def test_learning_cache_can_be_switched_off(self):
        for name in ('TRAINING_PLAN_LEARNING_CACHE_SECONDS', 'LEARNER_RESPONSE_CACHE_SECONDS'):
            with self.subTest(switch=name):
                cache.clear()
                self.builds.clear()
                os.environ.pop('TRAINING_PLAN_LEARNING_CACHE_SECONDS', None)
                os.environ.pop('LEARNER_RESPONSE_CACHE_SECONDS', None)
                os.environ[name] = '0'
                self.get()
                self.get()
                self.assertEqual(self.builds, ['learning', 'learning'])

    def test_other_sections_keep_the_shared_rule(self):
        # Unset (local): not cached.
        self.get('upcoming')
        self.get('upcoming')
        self.assertEqual(self.builds, ['upcoming', 'upcoming'])
        # AWS sets 30 s for every learner read.
        os.environ['LEARNER_RESPONSE_CACHE_SECONDS'] = '30'
        self.builds.clear()
        for section in ('upcoming', 'contract', 'overview', None):
            self.get(section)
            self.get(section)
        self.assertEqual(self.builds, ['upcoming', 'contract', 'overview', None])
        request = RequestFactory().get(self.path, {'section': 'upcoming'})
        self.assertEqual(tpd.response_cache_seconds(request), 30)

    def test_a_learner_write_rebuilds_the_next_read(self):
        self.get()
        # Any successful write under the learner's own learner_api paths.
        middleware = response_cache.LearnerReadCacheMiddleware(lambda request: HttpResponse(status=201))
        middleware(RequestFactory().post('/learner_api/evidence/commercial/125/'))
        self.get()
        self.assertEqual(self.builds, ['learning', 'learning'])
        # Another learner's write leaves this learner's entry alone.
        middleware(RequestFactory().post('/learner_api/evidence/commercial/999/'))
        self.get()
        self.assertEqual(self.builds, ['learning', 'learning'])

    def test_a_curriculum_save_rebuilds_the_next_read(self):
        self.get()
        self.epoch.return_value = 42  # any module/week/component/group/holiday save
        self.get()
        self.get()
        self.assertEqual(self.builds, ['learning', 'learning'])

    def test_viewers_never_share_an_entry(self):
        self.get(account=(9, 'learner'))
        self.get(account=(3, 'coach'))
        self.get(account=(9, 'admin'))
        self.assertEqual(self.builds, ['learning', 'learning', 'learning'])

    def test_failures_are_not_cached(self):
        self.read.side_effect = DatabaseError('canceling statement due to statement timeout')
        with self.assertLogs('learner_api.training_plan_dashboard', level='ERROR'):
            first, second = self.get(), self.get()
        self.assertEqual((first.status_code, second.status_code), (503, 503))
        self.assertEqual(self.read.call_count, 2)

    def test_an_unreadable_curriculum_epoch_skips_the_cache(self):
        self.epoch.side_effect = RuntimeError('database unavailable')
        first, second = self.get(), self.get()
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(self.builds, ['learning', 'learning'])

    def test_case_file_reads_of_one_path_keep_their_own_sections(self):
        """coach_api.case_file copies the coach's request and replaces path and GET only."""
        os.environ['LEARNER_RESPONSE_CACHE_SECONDS'] = '30'
        coach = RequestFactory().get('/coach_api/coach/case-file/125/learning-plan', {'resource': 'schedule'})
        coach.login_account = SimpleNamespace(pk=3, role='coach')
        bodies = {}
        for section in ('overview', 'contract', 'overview', 'contract'):
            delegated = copy(coach)
            delegated.path = delegated.path_info = self.path
            delegated.GET = QueryDict('', mutable=True)
            delegated.GET.update({'section': section})
            bodies.setdefault(section, []).append(json.loads(self.view(delegated, kind='commercial', pk=125).content))
        self.assertEqual(self.builds, ['overview', 'contract'])
        self.assertEqual([body['section'] for body in bodies['overview']], ['overview', 'overview'])
        self.assertEqual([body['section'] for body in bodies['contract']], ['contract', 'contract'])

    def test_query_parameters_are_part_of_the_key(self):
        def key(params):
            request = RequestFactory().get(self.path, params)
            request.login_account = SimpleNamespace(pk=9, role='learner')
            return response_cache._key(request, 'training-plan-dashboard', 'commercial', 125)
        self.assertEqual(key({'section': 'learning'}), key({'section': 'learning'}))
        self.assertNotEqual(key({'section': 'learning'}), key({'section': 'upcoming'}))
        self.assertNotEqual(key({'section': 'learning'}), key({}))
