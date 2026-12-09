"""Real SQL/transactions and HTTP orchestration, in the disposable database only."""
import inspect
import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch as mock_patch

from django.db import connection, connections, transaction
from django.http import JsonResponse
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext

from curriculum_api.catalogue.api.module_commands import curriculum_module_detail
from curriculum_api.catalogue.application.structure_revisions import module_structure_revision
from curriculum_api.catalogue.domain.authoring_errors import ModuleAuthoringValidationError
from curriculum_api.catalogue.infrastructure.module_calendar import (
    prepare_module_decision_change, persist_module_decision_change, module_decision_result,
)
from curriculum_api.catalogue.infrastructure.holiday_store import store_module_decisions
from curriculum_api.catalogue.infrastructure.runtime_config import STRUCTURE_REVISION_SOURCES
from curriculum_api.catalogue.tests.module_calendar_postgresql import ModuleCalendarPostgreSQL, query


def read_rows(table, where='', params=None, order_sql='', **kwargs):
    if table not in {'modules', 'module_calendar_holidays'}:
        return []
    with connection.cursor() as cursor:
        cursor.execute('SELECT * FROM curriculum.' + table + ' WHERE module_catalogue_id=%s', params)
        return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def revision(module_id='M1', source_rows=None):
    return module_structure_revision(module_id, source_rows=source_rows,
        ensure_module_authoring_tables=lambda: None, STRUCTURE_REVISION_SOURCES=STRUCTURE_REVISION_SOURCES,
        connection_vendor=lambda: 'postgresql', AUTHORING_COMPONENTS_TABLE='components', AUTHORING_KSB_MAPPINGS_TABLE='ksb_mappings',
        compact_authoring_rows=read_rows, authoring_fetch_all=read_rows, logger=Mock(),
        column_names=lambda _: set(), STRUCTURE_REVISION_VOLATILE_COLUMNS={'updated_at', 'created_at'})


def payload(value='include', **extra):
    return {'expectedRevision': revision(), 'holidayDecisionScope': ['H'],
            'holidayDecisions': [{'calendarHolidayId': 'H', 'decision': value}], **extra}


def choices():
    return query('SELECT module_catalogue_id,calendar_holiday_id,decision FROM curriculum.module_calendar_holidays ORDER BY 1,2')


def patch(data, *, fail=False, role='staff', invalidate=None, lease=None, result_revision=None):
    from curriculum_api.catalogue.domain.values import clean_str, parse_date, parse_int
    from login.api_gate import refusal_for
    invalidator = invalidate or Mock()
    request = RequestFactory().patch('/curriculum_api/curriculum/modules/M1/', data=json.dumps(data), content_type='application/json')
    account = SimpleNamespace(role=role, pk=100) if role else None
    refused = refusal_for(request.path, account, method='PATCH')
    if refused is not None:
        return refused, {}
    row = read_rows('modules', params=['M1'])[0]
    def write_structure(module_id, value, **kwargs):
        assert kwargs == {'defer_invalidation': True}
        query('UPDATE curriculum.modules SET title=%s WHERE module_catalogue_id=%s', [value['title'], module_id])
        transaction.on_commit(invalidator)
        if fail:
            raise ModuleAuthoringValidationError([{'path': 'title', 'message': 'Synthetic writer failure'}])
        return {'title': value['title']}
    caps = {k: Mock() for k, p in inspect.signature(curriculum_module_detail).parameters.items()
            if p.kind == p.KEYWORD_ONLY and p.default == p.empty}
    caps.update(JsonResponse=JsonResponse, ModuleAuthoringValidationError=ModuleAuthoringValidationError,
        AUTHORING_MODULES_TABLE='modules', COURSE_PRICING_FIELDS=[], transaction=transaction,
        clean_str=clean_str, parse_date=parse_date, parse_int=parse_int,
        json_body=lambda r: json.loads(r.body), json_error=lambda message, status=400, **kw: JsonResponse({'error': message, **kw}, status=status),
        requested_expected_revision=lambda r, p: p.get('expectedRevision', ''),
        resolve_stored_module_catalogue_id=lambda value: value, authoring_module_exists=lambda _: row,
        archived_programme_module_edit_error=lambda *a, **k: None,
        check_structure_save=lease or Mock(return_value=None),
        module_structure_revision=result_revision or revision,
        prepare_module_calendar=lambda ident, p, expected: prepare_module_decision_change(ident, p, expected,
            read_revision=revision, policy_write=lambda *a: {}),
        persist_module_calendar=lambda ident, change: persist_module_decision_change(ident, change, invalidate=invalidator),
        read_module_calendar=module_decision_result,
        curriculum_name_only_patch=lambda *a, **k: False,
        get_authoring_structure_payload=lambda _: {'catalogueId': 'M1', 'title': row['title'], 'weekStructure': []},
        resize_authoring_week_structure_preserving_content=lambda rows, count: rows,
        default_completion_payload=lambda: {}, merged_weekly_schedule=lambda *a: [], merged_week_starts_on=lambda *a: None,
        module_schedule_view=lambda p: p, tutor_assignment_delivery_day_error=lambda *a, **k: None,
        module_schedule_assignment_changed=lambda *a: False, normalise_ksb_profile_source_value=lambda x: x,
        save_module_authoring_structure=Mock(side_effect=write_structure),
        lock_module_structure_row=lambda _: None)
    return curriculum_module_detail(request, 'M1', **caps), caps


class ModuleDecisionPersistence(ModuleCalendarPostgreSQL):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        query("ALTER TABLE curriculum.modules ADD COLUMN title text DEFAULT 'Original'")

    def setUp(self):
        super().setUp()
        query("UPDATE curriculum.modules SET title='Original'")

    def test_http_round_trip_and_no_structure_writer(self):
        definitions = query('SELECT * FROM curriculum.calendar_holidays ORDER BY id')
        before = query('SELECT * FROM curriculum.modules ORDER BY module_catalogue_id')
        response, caps = patch(payload())
        self.assertEqual(response.status_code, 200, response.content)
        result = json.loads(response.content)
        self.assertEqual(result['module']['holidayCalendar']['decisions'], [{'calendarHolidayId': 'H', 'decision': 'include'}])
        self.assertEqual(result['module']['holidayCalendar']['effectiveHolidays'][0]['id'], 'public-H')
        self.assertEqual(result['teamsCalendarsToUpdate'], [])
        caps['save_module_authoring_structure'].assert_not_called()
        caps['notify_staff_assignment_change'].assert_not_called()
        caps['stale_teams_calendar_modules'].assert_not_called()
        self.assertEqual(query('SELECT * FROM curriculum.modules ORDER BY module_catalogue_id'), before)
        self.assertEqual(query('SELECT * FROM curriculum.calendar_holidays ORDER BY id'), definitions)
        self.assertEqual(choices(), [('M1', 'H', 'include')])

    def test_unique_upsert_preserves_row_identity_and_stable_revision(self):
        self.assertEqual(patch(payload())[0].status_code, 200)
        row = query('SELECT id,created_at,updated_at FROM curriculum.module_calendar_holidays')[0]
        token = revision()
        self.assertEqual(patch(payload())[0].status_code, 200)
        self.assertEqual(query('SELECT id,created_at,updated_at FROM curriculum.module_calendar_holidays')[0], row)
        self.assertEqual(revision(), token)
        self.assertEqual(patch(payload('exclude'))[0].status_code, 200)
        self.assertNotEqual(revision(), token)
        self.assertEqual(query('SELECT id FROM curriculum.module_calendar_holidays')[0][0], row[0])

    def test_reset_retains_hidden_archived_and_other_owner_links(self):
        query("INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES ('M1','H','include'),('M1','A','include'),('M1','U','exclude'),('M2','H','exclude')")
        response, _ = patch({'expectedRevision': revision(), 'holidayDecisionScope': ['H'], 'resetHolidayDecisions': True})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(choices(), [('M1','A','include'), ('M1','U','exclude'), ('M2','H','exclude')])

    def test_empty_only_removes_explicit_editable_scope(self):
        patch(payload())
        response, _ = patch(payload(holidayDecisions=[]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(choices(), [])

    def test_false_reset_does_not_delete_and_missing_revision_is_refused(self):
        patch(payload())
        response, _ = patch({'expectedRevision': revision(), 'resetHolidayDecisions': False})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(choices(), [('M1','H','include')])
        with CaptureQueriesContext(connection) as queries:
            response, _ = patch({'holidayDecisions': [], 'holidayDecisionScope': ['H']})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(any('FOR UPDATE' in q['sql'] for q in queries))

    def test_stale_revision_does_not_write_or_invalidate(self):
        invalidator = Mock()
        response, _ = patch(payload(expectedRevision='stale'), invalidate=invalidator)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(choices(), [])
        invalidator.assert_not_called()

    def test_unauthorized_roles_are_refused_before_owner_lock(self):
        for role, status in ((None, 401), ('learner', 403), ('employer', 403)):
            with self.subTest(role=role), CaptureQueriesContext(connection) as queries:
                response, _ = patch({'holidayDecisions': []}, role=role)
                self.assertEqual(response.status_code, status)
                self.assertEqual(len(queries), 0)

    def test_existing_owner_reservation_refusal_preserves_decisions(self):
        refused = Mock(return_value=JsonResponse({'error': 'Reserved'}, status=409))
        response, _ = patch(payload(), lease=refused)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(choices(), [])
        self.assertEqual(refused.call_args.args[1], 'M1')

    def test_actual_field_reservation_blocks_decisions_and_mixed_save(self):
        import time
        from curriculum_api.catalogue.api import module_collaboration as owner
        from curriculum_api.catalogue.domain.module_collaboration_state import field_key
        from login import sessions
        key = field_key('module', 'M1', 'holidayDecisions')
        store = Mock()
        store.read.return_value = {
            'members': {'other': {'account': '8', 'connection': 'socket', 'expires': time.time() + 60}},
            'leases': {key: {'editor': 'other', 'connection': 'socket', 'name': 'Synthetic editor',
                             'token': 'proof', 'expires': time.time() + 60}},
        }
        with mock_patch.object(owner, 'enabled', return_value=True), \
             mock_patch.object(owner, 'get_store', return_value=store), \
             mock_patch.object(sessions, 'authenticate_request', return_value=SimpleNamespace(role='staff', pk=7)):
            for extra in ({}, {'title': 'Changed'}):
                response, caps = patch(payload(**extra), lease=owner.check_structure_save)
                self.assertEqual(response.status_code, 409, response.content)
                self.assertEqual(json.loads(response.content)['code'], 'module_edit_reserved')
                self.assertEqual(choices(), [])
                caps['save_module_authoring_structure'].assert_not_called()

    def test_response_revision_is_captured_before_commit_callbacks(self):
        captured = []
        def committed():
            captured.append(revision())
            query("UPDATE curriculum.modules SET title='Concurrent later edit' WHERE module_catalogue_id='M1'")
        response, _ = patch(payload(), invalidate=committed)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['revision'], captured[0])
        self.assertNotEqual(revision(), captured[0])

    def test_unavailable_response_revision_rolls_back_decisions(self):
        invalidator = Mock()
        response, _ = patch(payload(), result_revision=lambda _: '', invalidate=invalidator)
        self.assertEqual(response.status_code, 503, response.content)
        self.assertEqual(choices(), [])
        invalidator.assert_not_called()

    def test_commit_callback_not_published_inside_transaction_or_rollback(self):
        invalidator = Mock()
        with transaction.atomic():
            response, _ = patch(payload(), invalidate=invalidator)
            self.assertEqual(response.status_code, 200)
            invalidator.assert_not_called()
        invalidator.assert_called_once_with()
        previous = choices()
        invalidator.reset_mock()
        with self.assertRaisesRegex(ValueError, 'abort'):
            with transaction.atomic():
                patch(payload('exclude'), invalidate=invalidator)
                raise ValueError('abort')
        self.assertEqual(choices(), previous)
        invalidator.assert_not_called()

    def test_mixed_structural_failure_rolls_back_everything(self):
        invalidator = Mock()
        response, caps = patch(payload(title='Changed'), fail=True, invalidate=invalidator)
        self.assertEqual(response.status_code, 400, response.content)
        caps['save_module_authoring_structure'].assert_called_once()
        self.assertEqual(query("SELECT title FROM curriculum.modules WHERE module_catalogue_id='M1'"), [('Original',)])
        self.assertEqual(choices(), [])
        invalidator.assert_not_called()

    def test_mixed_success_commits_structure_and_choices_without_calendar_rewrite(self):
        response, caps = patch(payload(title='Changed'))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(query("SELECT title FROM curriculum.modules WHERE module_catalogue_id='M1'"), [('Changed',)])
        self.assertEqual(choices(), [('M1','H','include')])
        self.assertNotIn('holidayDecisions', caps['save_module_authoring_structure'].call_args.args[1])
        self.assertEqual(json.loads(response.content)['teamsCalendarsToUpdate'], [])

    def test_two_writers_same_revision_accept_exactly_one(self):
        data, locked, release, attempted = payload(), threading.Event(), threading.Event(), threading.Event()
        outcomes, errors = [], []
        def writer(first):
            try:
                def observe(execute, sql, params, many, context):
                    if 'FOR UPDATE' in sql and not first:
                        attempted.set()
                    result = execute(sql, params, many, context)
                    if 'FOR UPDATE' in sql and first:
                        locked.set()
                        if not release.wait(3):
                            raise AssertionError('coordination timeout')
                    return result
                with connection.execute_wrapper(observe):
                    outcomes.append(patch(data)[0].status_code)
            except BaseException as exc:
                errors.append(exc)
            finally:
                connections.close_all()
        first = threading.Thread(target=writer, args=(True,))
        second = threading.Thread(target=writer, args=(False,))
        first.start()
        try:
            self.assertTrue(locked.wait(3))
            second.start()
            self.assertTrue(attempted.wait(3))
        finally:
            release.set()
            first.join(6)
            if second.ident:
                second.join(6)
        self.assertEqual(errors, [])
        self.assertEqual(sorted(outcomes), [200, 409])
        self.assertEqual(choices(), [('M1','H','include')])

    def test_direct_store_requires_transaction(self):
        with self.assertRaises(RuntimeError):
            store_module_decisions('M1', {'remove': [], 'upsert': []}, connection=connection)
