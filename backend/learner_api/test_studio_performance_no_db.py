"""Real Weekly calculations with isolated SQL/evidence boundaries."""
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from coach_api import weekly_learning as weekly
from learner_api import studio_eligibility, studio_read_context
from learner_api.weekly_read_cache import weekly_read_scope, reuse_weekly_read


class Cursor:
    def __init__(self, fixture):
        self.fixture = fixture

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, sql, params):
        f = self.fixture
        f.queries.append(sql)
        if 'SELECT m.module_catalogue_id AS id' in sql:
            result = f.modules
        elif 'SELECT id,module_catalogue_id,week_number' in sql:
            result = f.authored
        elif 'SELECT c.id,c.week_id' in sql:
            result = f.components
        elif 'WITH markers AS' in sql:
            result = []
        elif 'SELECT c.id,c.title,c.type,' in sql:
            result = [row for row in f.details if row['id'] in params[0]]
        else:
            raise AssertionError('Unexpected SQL in isolated Weekly fixture')
        self.description = [(key,) for key in result[0]] if result else []
        self.data = [tuple(row.values()) for row in result]

    def fetchall(self):
        return deepcopy(self.data)


class PreparedWeeklyTests(TestCase):
    def setUp(self):
        self.queries = []
        self.modules = [{'id': 'M1', 'title': 'Module', 'start_date': date(2026, 12, 1),
                         'end_date': date(2027, 1, 31), 'source_weekly_display': None}]
        self.authored = [dict(id=f'W{n}', module_catalogue_id='M1', week_number=n,
            title=f'Week {n}', holiday_note_enabled=False, holiday_note='', display_order=n) for n in (1, 2)]
        self.components = [dict(id=f'A{n}', week_id=f'W{n}', module_catalogue_id='M1', type='reading',
            quiz_id=None, is_quiz=False, has_content=True) for n in (1, 2)]
        self.details = [dict(id=f'A{n}', title=f'Activity {n}', type='reading',
            ksb_mappings=[{'code': 'K1'}], expected_otjh=2, duration_minutes=None,
            quiz_title=None, quiz_duration=None, quiz_time_unit=None, linked_quiz_id=None,
            resolved_quiz_id=None, quiz_questions=None, fallback_ksb_mappings=None) for n in (1, 2)]
        self.slots = [dict(slotNumber=n, date=day, type='live-session', weekId=f'W{n}',
            sessionNumber=n, weekTitle=f'Week {n}') for n, day in ((1, '2026-12-21'), (2, '2026-12-28'))]
        self.source = SimpleNamespace(pk=7, id=7, email='synthetic@example.invalid',
            _canonical_training_plan=[{'moduleId': 'M1'}],
            _canonical_profile={'id': 10, 'enrolment_id': 7, 'learner_type': 'commercial'})
        self.profile = MagicMock()
        self.profile.progress_entries.filter.return_value.filter.return_value.values.return_value = [
            dict(kind='component', component_ref='A2', quiz_ref=None, passed=True, submitted_at=None)]
        self.context = SimpleNamespace(source=self.source, profile=self.profile)
        self.enterContext(patch.object(weekly, 'connections', {'enrolment': SimpleNamespace(
            vendor='sqlite', cursor=lambda: Cursor(self))}))
        clock = self.enterContext(patch.object(weekly, 'datetime', wraps=datetime))
        clock.now.return_value = datetime(2026, 12, 29, tzinfo=timezone.utc)
        self.enterContext(patch('learner_api.learning_plan._effective_plan_ids', return_value=['M1']))
        self.enterContext(patch('learner_api.canonical_learning.curriculum_module_ids_for', return_value=[]))
        self.enterContext(patch('learner_api.canonical_learning.weekly_hour_records', return_value=[{
            'module_ref': 'M1', 'component_ref': 'A2', 'kind': 'component', 'actual_seconds': 3600,
            'accepted': True, 'submitted_at': '2026-12-29', 'reporting_month': '2026-12'}]))
        self.enterContext(patch('learner_api.attendance_lectures.read_native_occurrences', return_value=[]))
        self.evidence = self.enterContext(patch.object(weekly, 'read_weekly_live_evidence', return_value=([], [])))
        def attach(modules, spine, *args, **kwargs):
            for module in modules:
                spine[module['id']]['curriculumSlots'] = deepcopy(self.slots)
        self.enterContext(patch('learner_api.training_plan_dashboard.attach_curriculum_slots', side_effect=attach))

    def test_prepared_default_matches_full_weekly_and_skips_evidence_until_resume(self):
        expected = weekly.read_weekly_learning(self.context, module_navigation=True, include_actions=True)
        self.evidence.reset_mock()
        prepared = weekly.PreparedStudioWeek(self.context)
        self.evidence.assert_not_called()
        actual = prepared.read()
        self.assertEqual(actual, expected)
        self.evidence.assert_called_once()
        self.assertEqual(actual['selectedWeek']['activities'][0]['status'], 'completed')
        self.assertEqual(actual['selectedWeek']['activities'][0]['actualHours'], 1)
        self.assertEqual(actual['selectedWeek']['activities'][0]['ksbCodes'], ['K1'])
        self.assertEqual(prepared.read(), actual)
        self.evidence.assert_called_once()
        prepared.close()

    def test_explicit_week_resumes_prepared_schedule_without_reloading_modules(self):
        expected = weekly.read_weekly_learning(self.context, 'M1:1', module_id='M1',
            module_navigation=True, prefer_current=False, include_actions=True)
        self.queries.clear()
        prepared = weekly.PreparedStudioWeek(self.context)
        actual = prepared.read('M1:1')
        self.assertEqual(actual, expected)
        self.assertEqual(sum('SELECT m.module_catalogue_id AS id' in sql for sql in self.queries), 1)
        prepared.close()

    def test_unknown_week_still_fails(self):
        prepared = weekly.PreparedStudioWeek(self.context)
        with self.assertRaises(LookupError):
            prepared.read('M1:999')
        with self.assertRaises(LookupError):
            prepared.read()
        prepared.close()

    def test_generated_unsupported_week_preserves_authoritative_evidence_path(self):
        self.slots[0]['weekId'] = None
        expected = weekly.read_weekly_learning(self.context, module_navigation=True, include_actions=True)
        self.evidence.reset_mock()
        prepared = weekly.PreparedStudioWeek(self.context)
        self.evidence.assert_called_once()
        self.assertEqual(prepared.read(), expected)
        self.evidence.assert_called_once()
        prepared.close()

    def test_points_can_close_after_selection_without_loading_attendance(self):
        prepared = weekly.PreparedStudioWeek(self.context)
        self.assertEqual(prepared.navigation['selectedWeek']['weekId'], 'M1:2')
        prepared.close()
        self.evidence.assert_not_called()

    def test_reading_past_and_future_selection_match_weekly(self):
        cases = [
            [('2026-12-01', 'live-session'), ('2026-12-08', 'live-session')],
            [('2027-01-04', 'live-session'), ('2027-01-11', 'live-session')],
            [('2026-12-21', 'live-session'), ('2026-12-28', 'reading-week')],
        ]
        for values in cases:
            with self.subTest(values=values):
                for slot, (day, kind) in zip(self.slots, values):
                    slot.update(date=day, type=kind)
                expected = weekly.read_weekly_learning(self.context, module_navigation=True, include_actions=True)
                prepared = weekly.PreparedStudioWeek(self.context)
                self.assertEqual(prepared.read(), expected)
                prepared.close()

    def test_available_content_policy_keeps_exact_weekly_default(self):
        self.modules[0]['source_weekly_display'] = [{}]
        policy = {'M1': {'weekDates': {'W1': '2026-12-28', 'W2': '2026-12-21'}}}
        with patch.object(weekly, 'display_policies', return_value=policy), \
             patch('learner_api.placement_links.placement_ids', return_value={'cohort_id': 'C'}):
            expected = weekly.read_weekly_learning(self.context, module_navigation=True, include_actions=True)
            prepared = weekly.PreparedStudioWeek(self.context)
            self.assertEqual(prepared.navigation['selectedWeek']['weekId'], 'M1:1')
            self.assertEqual(prepared.read(), expected)
            prepared.close()

    def test_overlapping_modules_use_weekly_order_before_any_studio_allowlist(self):
        self.source._canonical_training_plan.append({'moduleId': 'OTHER'})
        self.modules.insert(0, {**self.modules[0], 'id': 'OTHER', 'title': 'Other module',
                                'start_date': date(2026, 11, 30)})
        with patch('learner_api.learning_plan._effective_plan_ids', return_value=['M1', 'OTHER']):
            expected = weekly.read_weekly_learning(self.context, module_navigation=True, include_actions=True)
            prepared = weekly.PreparedStudioWeek(self.context)
            self.assertEqual(prepared.navigation['selectedWeek']['weekId'], 'OTHER:2')
            self.assertEqual(prepared.read(), expected)
            prepared.close()

    def test_evidence_failure_does_not_turn_into_cached_partial_success(self):
        prepared = weekly.PreparedStudioWeek(self.context)
        self.evidence.side_effect = ValueError('synthetic evidence failure')
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, 'evidence failure'):
                prepared.read()
        self.evidence.assert_called_once()
        prepared.close()


    def test_postgres_home_uses_existing_pool_lease_and_request_context(self):
        from threading import BoundedSemaphore, get_ident
        parent = get_ident()
        pool = BoundedSemaphore(1)
        pool.acquire()  # The request already owns the only available connection.
        self.addCleanup(pool.release)
        connection = weekly.connections['enrolment']
        connection.vendor = 'postgresql'
        def batch(_connection, statements):
            result = []
            for sql, params in statements:
                cursor = Cursor(self)
                cursor.execute(sql, params)
                result.append([dict(zip((c[0] for c in cursor.description), row)) for row in cursor.fetchall()])
            return result
        with studio_read_context.studio_read_scope() as state:
            def ledger(owner):
                if get_ident() != parent:
                    if not pool.acquire(timeout=.05):
                        raise RuntimeError('synthetic pool exhausted by child reader')
                    pool.release()
                self.assertIs(studio_read_context.current_studio_read(), state)
                self.assertEqual(get_ident(), parent)
                return []
            with patch.object(studio_read_context, 'read_batch', side_effect=batch), \
                 patch('learner_api.canonical_learning.weekly_hour_records', side_effect=ledger) as read:
                prepared = weekly.PreparedStudioWeek(self.context)
                prepared.read()
                prepared.close()
                read.assert_called_once()

    def test_ledger_error_stays_an_error_on_repeated_prepared_read(self):
        prepared = weekly.PreparedStudioWeek(self.context)
        with patch('learner_api.canonical_learning.weekly_hour_records', side_effect=RuntimeError('ledger unavailable')) as read:
            for _ in range(2):
                with self.assertRaisesRegex(RuntimeError, 'ledger unavailable'):
                    prepared.read()
            read.assert_called_once()
        prepared.close()


class StudioReadScopeTests(TestCase):
    def test_eligibility_reused_only_within_same_request_and_identity(self):
        with patch.object(studio_eligibility, '_resolve_eligibility', return_value={'eligible': True, 'moduleId': 'M'}) as read:
            with studio_read_context.studio_read_scope():
                result = studio_eligibility.resolve_eligibility('commercial', 7)
                result['eligible'] = False
                self.assertTrue(studio_eligibility.resolve_eligibility('commercial', 7)['eligible'])
                self.assertEqual(read.call_count, 1)
                studio_eligibility.resolve_eligibility('commercial', 8)
                studio_eligibility.resolve_eligibility('apprenticeship', 7)
                self.assertEqual(read.call_count, 3)
            studio_eligibility.resolve_eligibility('commercial', 7)
            self.assertEqual(read.call_count, 4)

    def test_scope_closes_plans_and_clears_context_on_failure(self):
        plan = MagicMock()
        with self.assertRaises(ValueError):
            with studio_read_context.studio_read_scope() as state:
                state['plans']['one'] = plan
                raise ValueError('synthetic failure')
        plan.close.assert_called_once()
        self.assertIsNone(studio_read_context.current_studio_read())

    def test_cleanup_failure_still_discards_request_state(self):
        plan = MagicMock()
        plan.close.side_effect = ValueError('synthetic close failure')
        with self.assertRaises(ValueError):
            with studio_read_context.studio_read_scope() as state:
                state['plans']['one'] = plan
        self.assertIsNone(studio_read_context.current_studio_read())

    def test_repository_cache_is_request_scoped_and_returns_independent_rows(self):
        from old_otjh import repository
        with patch.object(repository, '_query_rows', return_value=[{'value': 1}]) as read, \
             patch('learner_api.journal_sources.retained_journal_sql', side_effect=lambda sql: sql):
            with studio_read_context.studio_read_scope(), repository.request_read_scope():
                repository.query('SELECT value WHERE owner=%s', [7])[0]['value'] = 99
                with repository.request_read_scope():
                    self.assertEqual(repository.query('SELECT value WHERE owner=%s', [7]), [{'value': 1}])
                self.assertEqual(read.call_count, 1)
                repository.query('SELECT value WHERE owner=%s', [8])
                self.assertEqual(read.call_count, 2)
            with studio_read_context.studio_read_scope(), repository.request_read_scope():
                repository.query('SELECT value WHERE owner=%s', [7])
            self.assertEqual(read.call_count, 3)

    def test_nested_fact_cache_is_shared_only_inside_studio(self):
        calls = []
        @reuse_weekly_read
        def read(value):
            calls.append(value)
            return {'value': value}
        with studio_read_context.studio_read_scope(), weekly_read_scope():
            read(7)
            with weekly_read_scope():
                read(7)
            self.assertEqual(calls, [7])
        with weekly_read_scope():
            read(7)
            with weekly_read_scope():
                read(7)
        self.assertEqual(calls, [7, 7, 7])

    def test_batch_sends_independent_statements_before_fetching(self):
        events = []
        class BatchCursor:
            description = [('value',)]
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def execute(self, sql, params): events.append(sql); self.value = params[0]
            def fetchall(self): events.append('fetch'); return [(self.value,)]
        @contextmanager
        def pipeline():
            events.append('begin')
            yield
            events.append('sync')
        connection = SimpleNamespace(cursor=BatchCursor, connection=SimpleNamespace(pipeline=pipeline),
                                     wrap_database_errors=nullcontext())
        result = studio_read_context.read_batch(connection, [('SELECT one', [None]), ('SELECT two', [date(2026, 1, 1)])])
        self.assertEqual(result, [[{'value': None}], [{'value': date(2026, 1, 1)}]])
        self.assertEqual(events, ['begin', 'SELECT one', 'SELECT two', 'sync', 'fetch', 'fetch'])
