"""Synthetic PostgreSQL selection/HTTP concurrency tests; isolated runner only."""
from contextlib import ExitStack
from copy import deepcopy
import ast
import json
import inspect
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch

from django.db import connection, connections, transaction
from django.test import RequestFactory
from django.http import JsonResponse
from curriculum_api import calendar_holidays as ch
from curriculum_api.catalogue.api.cohort_commands import curriculum_cohort_detail, create_curriculum_cohort
from curriculum_api.catalogue.domain.holiday_identity import AmbiguousHolidayIdentity
from curriculum_api.catalogue.tests.test_calendar_selection_safety_no_db import cohort_caps, revision


def query(sql, args=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, args)
        return cursor.fetchall() if cursor.description else []


def store(payload, cohort='C', invalidate=lambda: None):
    from curriculum_api.catalogue.infrastructure import holiday_store as impl
    return impl.store_cohort_choices(dict(payload, cohort_id=cohort), [], CHOICES_TABLE=ch.CHOICES_TABLE,
        TABLE=ch.TABLE, _id_list=impl._id_list, _ref=ch._ref, cohort_choices=ch.cohort_choices,
        connection=connection, in_use=lambda: True, invalidate=invalidate, transaction=transaction)


def rows():
    return query('SELECT cohort_id, calendar_holiday_id, decision FROM curriculum.cohort_calendar_holidays ORDER BY 1,2')


def current_revision():
    def read(table, where, params, **kw):
        with connection.cursor() as cursor:
            cursor.execute(f'SELECT * FROM curriculum.{table} WHERE {where}', params)
            return [dict(zip([d[0] for d in cursor.description], r)) for r in cursor.fetchall()]
    return revision(read)


def tree_persistence(*, fail=False, invalidated=lambda: None, prepared=lambda: None):
    """Compile both ACTUAL composition functions, with explicit synthetic ports.

    The payload rules and hierarchy writer are imported unchanged by those
    functions; the owner/relationship reads, locks and writes use real PostgreSQL.
    No copied implementation or legacy views import is used.
    """
    path = Path(__file__).parents[1] / 'infrastructure/cohort_persistence_composition.py'
    source = ast.parse(path.read_text(encoding='utf-8'))
    names = {'cohort_authoring_payload', 'persist_cohort_authoring_detail'}
    nodes = [node for node in source.body if isinstance(node, ast.FunctionDef) and node.name in names]
    assert {node.name for node in nodes} == names

    def fetch(ident):
        prepared()
        record = query('SELECT cohort_id,color FROM curriculum.cohorts WHERE cohort_id=%s', [ident])[0]
        choices = ch.cohort_choices([ident]).get(ident, {})
        return dict(cohort_id=record[0], color=record[1],
                    excluded_holiday_ids=choices.get('excluded', []), _effective_calendar_policy=None)

    def upsert(table, keys, payload, **kwargs):
        assert connection.in_atomic_block
        assert table == 'cohorts' and keys == ['cohort_id']
        if 'color' in payload:
            query('UPDATE curriculum.cohorts SET color=%s WHERE cohort_id=%s',
                  [payload['color'], payload['cohort_id']])
        store(payload, payload['cohort_id'], invalidate=invalidated)
        if fail:
            raise ValueError('Synthetic failure after relationship replacement')
        return payload

    env = dict(connection=connection, transaction=transaction, logger=Mock(),
        COHORT_AUTHORING_DETAILS_TABLE='cohorts', authoring_upsert=upsert,
        authoring_table_name=lambda table: 'curriculum.' + table, fetch_cohort_row=fetch,
        canonical_programme_id=lambda ident, name: ident, get_program_config_rows=lambda: [],
        json_db_value=lambda value: value, program_config_by_id=lambda *args: None)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), env)
    return env['persist_cohort_authoring_detail']


TREE_COHORT = {'id': 'C', 'name': 'Synthetic', 'programmeId': 'P',
               'startDate': '2026-01-01', 'endDate': '2026-12-31'}
TREE_HOLIDAYS = [{'id': 'two', 'calendar_holiday_id': 'local:2', 'label': 'Synthetic',
                  'startDate': '2026-06-14', 'endDate': '2026-06-14', 'source': 'local'}]


class SelectionSafetyPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert connection.settings_dict['HOST'] == '127.0.0.1'
        assert connection.settings_dict['NAME'] == 'phase1f'
        query('CREATE SCHEMA curriculum')
        cls.addClassCleanup(lambda: query('DROP SCHEMA curriculum CASCADE'))
        query('CREATE TABLE curriculum.cohorts(cohort_id varchar(128) PRIMARY KEY, color text, end_date date, status text)')
        query('CREATE TABLE curriculum.calendar_holidays(id text PRIMARY KEY, source_record_id text NOT NULL)')
        query('''CREATE TABLE curriculum.cohort_calendar_holidays (
            id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            cohort_id varchar NOT NULL REFERENCES curriculum.cohorts(cohort_id) ON DELETE RESTRICT,
            calendar_holiday_id text NOT NULL REFERENCES curriculum.calendar_holidays(id) ON DELETE RESTRICT,
            decision varchar(10) NOT NULL CHECK(decision IN ('include','exclude')),
            UNIQUE(cohort_id,calendar_holiday_id))''')

    def setUp(self):
        query('DELETE FROM curriculum.cohort_calendar_holidays')
        query('DELETE FROM curriculum.calendar_holidays')
        query('DELETE FROM curriculum.cohorts')
        query("INSERT INTO curriculum.cohorts VALUES ('C','keep','2026-12-31','active'), ('OTHER','other','2026-12-31','active')")
        query("INSERT INTO curriculum.calendar_holidays VALUES ('local:1','shared'),('country:1','shared'),('local:2','two')")
        store({'holiday_ids': ['local:1'], 'excluded_holiday_ids': ['local:2']})
        store({'holiday_ids': ['country:1']}, 'OTHER')

    def test_omitted_empty_exclusion_precedence_and_unrelated_owner(self):
        store({'holiday_ids': []})
        self.assertEqual(rows(), [('C','local:2','exclude'), ('OTHER','country:1','include')])
        store({'holiday_ids': ['local:1','local:1'], 'excluded_holiday_ids': []})
        self.assertEqual(rows(), [('C','local:1','include'), ('OTHER','country:1','include')])
        store({'excluded_holiday_ids': ['local:1']})
        self.assertEqual(rows()[0], ('C','local:1','exclude'))
        self.assertEqual(query("SELECT color FROM curriculum.cohorts WHERE cohort_id='C'"), [('keep',)])

    def test_callbacks_wait_for_outer_commit_and_disappear_on_rollback(self):
        invalidate = Mock()
        with transaction.atomic():
            store({'holiday_ids': []}, invalidate=invalidate)
            invalidate.assert_not_called()
        invalidate.assert_called_once_with()
        before = rows()
        invalidate.reset_mock()
        with self.assertRaisesRegex(ValueError, 'abort'):
            with transaction.atomic():
                store({'holiday_ids': ['local:1']}, invalidate=invalidate)
                raise ValueError('abort')
        self.assertEqual(rows(), before)
        invalidate.assert_not_called()

    def test_ambiguity_preserves_all_relationships(self):
        before = rows()
        with self.assertRaises(AmbiguousHolidayIdentity):
            store({'holiday_ids': ['shared'], 'excluded_holiday_ids': []})
        self.assertEqual(rows(), before)

    def test_same_choices_do_not_change_revision_but_decision_does(self):
        first = current_revision()
        store({'holiday_ids': ['local:1'], 'excluded_holiday_ids': ['local:2']})
        self.assertEqual(current_revision(), first)
        store({'excluded_holiday_ids': []})
        self.assertNotEqual(current_revision(), first)

    def test_two_participating_writers_reread_omitted_list_after_owner_lock(self):
        locked, attempted, release, finished = [threading.Event() for _ in range(4)]
        errors = []
        def first():
            try:
                with transaction.atomic():
                    store({'excluded_holiday_ids': ['country:1']})
                    locked.set()
                    if not release.wait(3):
                        raise AssertionError('test coordination timeout')
            except BaseException as exc:
                errors.append(exc)
            finally:
                connections.close_all()
        def second():
            try:
                if not locked.wait(3):
                    raise AssertionError('test coordination timeout')
                def observe(execute, sql, params, many, context):
                    if 'for update' in sql:
                        attempted.set()
                    return execute(sql, params, many, context)
                with connection.execute_wrapper(observe):
                    store({'holiday_ids': ['local:2']})
                finished.set()
            except BaseException as exc:
                errors.append(exc)
            finally:
                connections.close_all()
        threads = [threading.Thread(target=first), threading.Thread(target=second)]
        for thread in threads:
            thread.start()
        try:
            self.assertTrue(attempted.wait(3))
            self.assertFalse(finished.wait(.1), 'second writer did not wait for the owner')
        finally:
            release.set()
            for thread in threads:
                thread.join(6)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(rows(), [('C','country:1','exclude'), ('C','local:2','include'), ('OTHER','country:1','include')])

    def patch(self, payload, fail=False):
        def fetch(_):
            r = query("SELECT cohort_id,color,end_date,status FROM curriculum.cohorts WHERE cohort_id='C'")[0]
            return dict(zip(('cohort_id','color','end_date','status'), r))
        caps = cohort_caps(fetch('C'), transaction)
        def persist(ident, updates, **kw):
            if 'color' in updates:
                query('UPDATE curriculum.cohorts SET color=%s WHERE cohort_id=%s', [updates['color'],ident])
            store(updates)
            if fail:
                raise AmbiguousHolidayIdentity('Synthetic validation rollback')
        caps.update(fetch_cohort_row=fetch, cohort_record_revision=lambda _: current_revision(),
            lock_record_row=lambda *a: query("SELECT cohort_id FROM curriculum.cohorts WHERE cohort_id='C' FOR UPDATE"),
            update_cohort_fields=persist)
        return curriculum_cohort_detail(RequestFactory().patch('/', json.dumps(payload), content_type='application/json'), 'C', **caps)

    def test_http_stale_supplied_revision_and_unguarded_compatibility(self):
        old = current_revision()
        store({'excluded_holiday_ids': []})
        before = rows()
        self.assertEqual(self.patch({'holidayIds': [], 'expectedRevision': old}).status_code, 409)
        self.assertEqual(rows(), before)
        self.assertEqual(self.patch({'holidayIds': []}).status_code, 200)
        self.assertEqual(rows(), [('OTHER','country:1','include')])

    def test_http_rollback_restores_owner_and_choices(self):
        before = rows()
        self.assertEqual(self.patch({'color':'changed','holidayIds':[]}, fail=True).status_code, 409)
        self.assertEqual(rows(), before)
        self.assertEqual(query("SELECT color FROM curriculum.cohorts WHERE cohort_id='C'"), [('keep',)])

    def test_two_http_writers_with_the_same_revision_accept_exactly_one(self):
        token = current_revision()
        start = threading.Barrier(2)
        results, errors = [], []
        def writer(selection):
            try:
                start.wait(3)
                response = self.patch({'expectedRevision': token, 'holidayIds': selection, 'excludedHolidayIds': []})
                results.append(response.status_code)
            except BaseException as exc:
                errors.append(exc)
            finally:
                connections.close_all()
        threads = [threading.Thread(target=writer, args=(selection,))
                   for selection in (['local:2'], ['country:1'])]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(6)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(sorted(results), [200, 409])
        self.assertEqual(len([row for row in rows() if row[0] == 'C']), 1)

    def test_create_caught_failure_rolls_back_partial_insert_and_callbacks(self):
        invalidated = Mock()
        def persist(*args, **kwargs):
            query("INSERT INTO curriculum.cohorts(cohort_id) VALUES ('NEW')")
            store({'holiday_ids':['local:1']}, 'NEW', invalidate=invalidated)
            raise ValueError('Synthetic validation failure')
        caps = {k:Mock() for k,p in inspect.signature(create_curriculum_cohort).parameters.items()
                if p.kind == p.KEYWORD_ONLY and p.default == p.empty}
        caps.update(transaction=transaction, require_fields=lambda p,f: [], clean_str=lambda v:str(v or ''),
            canonical_programme_id=lambda *a:'P', unique_cohort_id=lambda *a:'NEW',
            format_date=lambda v:str(v or ''), parse_notes_id_list=lambda v:list(v or []),
            archived_authoring_ids=lambda *a:set(), cohort_authoring_detail_rows=lambda:[],
            persist_cohort_authoring_detail=persist, JsonResponse=JsonResponse,
            invalidate_curriculum_cache=invalidated,
            json_error=lambda message,**kw:JsonResponse({'error':message},**kw))
        response = create_curriculum_cohort({'name':'New','programme':'P','endDate':'2026-12-31'}, **caps)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(query("SELECT * FROM curriculum.cohorts WHERE cohort_id='NEW'"), [])
        self.assertFalse(any(r[0] == 'NEW' for r in rows()))
        invalidated.assert_not_called()

    def test_release_uses_owner_lock_and_preserves_other_relationships(self):
        before = rows()
        with patch.object(ch, 'in_use', return_value=True), transaction.atomic():
            ch.release_cohorts('cohort_id = %s', ['C'])
            self.assertEqual(rows(), [('OTHER','country:1','include')])
            transaction.set_rollback(True)
        self.assertEqual(rows(), before)

    def test_tree_writer_waits_for_patch_before_materializing_omitted_exclusions(self):
        store({'excluded_holiday_ids': []})
        locked, attempted, release, prepared = [threading.Event() for _ in range(4)]
        errors = []
        persist = tree_persistence(prepared=prepared.set)
        def patch_writer():
            try:
                with transaction.atomic():
                    self.assertEqual(self.patch({'excludedHolidayIds': ['two']}).status_code, 200)
                    locked.set()
                    if not release.wait(3):
                        raise AssertionError('test coordination timeout')
            except BaseException as exc:
                errors.append(exc)
            finally:
                connections.close_all()
        def tree_writer():
            try:
                if not locked.wait(3):
                    raise AssertionError('test coordination timeout')
                def observe(execute, sql, params, many, context):
                    if 'for update' in sql:
                        attempted.set()
                    return execute(sql, params, many, context)
                with connection.execute_wrapper(observe):
                    self.assertIsNotNone(persist(TREE_COHORT, holiday_rows=TREE_HOLIDAYS, raise_on_error=True))
            except BaseException as exc:
                errors.append(exc)
            finally:
                connections.close_all()
        threads = [threading.Thread(target=patch_writer), threading.Thread(target=tree_writer)]
        for thread in threads:
            thread.start()
        try:
            self.assertTrue(attempted.wait(3))
            self.assertFalse(prepared.wait(.1), 'tree read selections before obtaining the owner lock')
        finally:
            release.set()
            for thread in threads:
                thread.join(6)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(rows(), [('C','local:2','exclude'), ('OTHER','country:1','include')])
        # An explicitly empty exclusion remains a deliberate replacement.
        tree_persistence()({**TREE_COHORT, 'excludedHolidayIds': []}, holiday_rows=TREE_HOLIDAYS)
        self.assertEqual(rows(), [('C','local:2','include'), ('OTHER','country:1','include')])

    def test_tree_caught_failure_rolls_back_owner_choices_and_callbacks(self):
        before = rows()
        invalidated = Mock()
        result = tree_persistence(fail=True, invalidated=invalidated)(
            {**TREE_COHORT, 'excludedHolidayIds': []}, holiday_rows=TREE_HOLIDAYS, extra={'color': 'changed'})
        self.assertIsNone(result)
        self.assertEqual(rows(), before)
        self.assertEqual(query("SELECT color FROM curriculum.cohorts WHERE cohort_id='C'"), [('keep',)])
        invalidated.assert_not_called()
