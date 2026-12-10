"""Real SQL and normalized storage, on the disposable calendar_3a runner only."""
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime, timezone
import json
import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from curriculum_api.catalogue.domain.calendar_policy import FIELDS, CalendarReferenceUnavailable
from curriculum_api.catalogue.infrastructure import calendar_country_reads as reads
from curriculum_api.catalogue.infrastructure import delivery_calendar_runtime as runtime
from curriculum_api.catalogue.infrastructure import database_reads, authoring_storage
from curriculum_api.catalogue.infrastructure.cache_runtime import curriculum_read_scope
from curriculum_api.catalogue.tests.test_calendar_reference_no_db import ROWS, INHERIT


def query(sql, params=None):
    with connection.cursor() as cursor:
        cursor.execute(sql, params or [])
        return database_reads.rows_as_dicts(cursor) if cursor.description else []


class CalendarReferencePostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert connection.settings_dict['NAME'] == 'phase1f'
        assert connection.settings_dict['HOST'] == '127.0.0.1'
        query('CREATE SCHEMA curriculum')
        cls.addClassCleanup(lambda: query('DROP SCHEMA curriculum CASCADE'))
        query('''CREATE TABLE curriculum.calendar_countries (
            country_code varchar(2) PRIMARY KEY, country_name text NOT NULL,
            is_supported boolean NOT NULL, default_weekend_days text[] NOT NULL)''')
        for table, key in (('cohorts', 'cohort_id'), ('modules', 'module_catalogue_id')):
            query(f'''CREATE TABLE curriculum.{table} (
                {key} text PRIMARY KEY, cohort_id_parent text,
                calendar_country_code varchar(2) REFERENCES curriculum.calendar_countries(country_code),
                observe_public_holidays boolean,
                weekend_days_mode varchar(10) NOT NULL DEFAULT 'inherit' CHECK (weekend_days_mode IN ('inherit','override')),
                weekend_days text[] NOT NULL DEFAULT ARRAY[]::text[] CHECK(cardinality(weekend_days)<=7 AND
                    weekend_days <@ ARRAY['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday']::text[]),
                created_at timestamptz, updated_at timestamptz)''')
        # Actual parent-column name on modules; no historical policy JSON columns.
        query('ALTER TABLE curriculum.modules RENAME COLUMN cohort_id_parent TO cohort_id')
        query('''CREATE TABLE curriculum.country_holiday_calendars (
            country varchar(2), year integer, fetched_at timestamptz, last_error text,
            holidays jsonb NOT NULL DEFAULT '[]'::jsonb)''')

    def setUp(self):
        self.atomic = transaction.atomic()
        self.atomic.__enter__()
        self.addCleanup(self.rollback)
        for row in ROWS:
            query('INSERT INTO curriculum.calendar_countries VALUES (%s,%s,%s,%s)', list(row.values()))
        query("INSERT INTO curriculum.cohorts(cohort_id) VALUES ('C')")
        query("INSERT INTO curriculum.modules(module_catalogue_id,cohort_id) VALUES ('M','C')")
        database_reads._TABLE_COLUMNS_CACHE.clear()
        database_reads._TABLE_COLUMNS_LISTED = False

    def rollback(self):
        transaction.set_rollback(True)
        self.atomic.__exit__(None, None, None)

    def module(self):
        return query("SELECT * FROM curriculum.modules WHERE module_catalogue_id='M'")[0]

    def persist(self, table, key, payload):
        # Exercise the actual SQL upsert and normalized null handling. All
        # revision/identity/holiday writers are inert synthetic capabilities.
        with ExitStack() as stack:
            for name in ('ensure_module_authoring_tables', 'note_live_rows', 'note_previous_content_modules', 'log_curriculum_storage'):
                stack.enter_context(patch.object(authoring_storage, name))
            stack.enter_context(patch.object(authoring_storage.curriculum_names, 'store_staff', side_effect=lambda t,p,c:(p,set())))
            stack.enter_context(patch.object(authoring_storage.write_shape, 'normalise', side_effect=lambda t,p,c:(p,set())))
            stack.enter_context(patch.object(authoring_storage.versioning, 'record_rows'))
            stack.enter_context(patch.object(authoring_storage.calendar_holidays, 'store_cohort_choices'))
            stack.enter_context(patch.object(authoring_storage, 'written_rows', side_effect=lambda t,r:r))
            stack.enter_context(patch('curriculum_api.catalogue.infrastructure.course_storage_writes.upsert', return_value=None))
            return authoring_storage.authoring_upsert(table, [key], payload,
                allow_null_columns={'calendar_country_code', 'observe_public_holidays'})

    def test_actual_country_read_and_once_per_operation(self):
        with CaptureQueriesContext(connection) as queries, curriculum_read_scope():
            a, b = reads.calendar_countries(), reads.calendar_countries()
        self.assertIs(a, b)
        self.assertEqual(a['GB']['country_name'], 'Synthetic Kingdom')
        self.assertEqual(len(queries), 1)
        self.assertIn('LIMIT 1001', queries[0]['sql'])

    def test_bulk_projection_is_two_queries_and_does_not_materialize_nulls(self):
        rows = [dict(self.module(), module_catalogue_id=f'SYN-{i}') for i in range(40)]
        before = deepcopy(rows)
        with CaptureQueriesContext(connection) as queries:
            result = reads.prepare_calendar_rows(rows)
        self.assertEqual(len(queries), 2)
        self.assertTrue(all(r['_effective_calendar_policy']['weekendDays'] == ['Sunday'] for r in result))
        self.assertEqual(rows, before)
        self.assertEqual({k:self.module()[k] for k in FIELDS}, INHERIT)

    def test_normalized_module_writer_preserves_false_empty_and_reset(self):
        incoming = {'calendarPolicy': dict(country='SA', observePublicHolidays=False, weekendDays=[])}
        values = runtime.policy_write(incoming, self.module(), 'modules')
        self.assertEqual(set(values), set(FIELDS))
        saved = self.persist('modules', 'module_catalogue_id', {'module_catalogue_id':'M', **values})
        self.assertEqual(saved['calendar_country_code'], 'SA')
        self.assertIs(saved['observe_public_holidays'], False)
        self.assertEqual(saved['weekend_days_mode'], 'override')
        self.assertEqual(saved['weekend_days'], [])
        reset = runtime.policy_write({'calendarPolicy':None}, saved, 'modules')
        self.persist('modules', 'module_catalogue_id', {'module_catalogue_id':'M', **reset})
        self.assertEqual({k:self.module()[k] for k in FIELDS}, INHERIT)

    def test_omitted_policy_does_not_write_or_materialize_configuration(self):
        before = self.module()
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(runtime.policy_write({'title':'Other edit'}, before, 'modules'), {})
        self.assertEqual(len(queries), 0)
        self.assertEqual(self.module(), before)

    def test_new_empty_policy_uses_reference_without_materializing_root_values(self):
        self.assertEqual(runtime.policy_write({'calendarPolicy': {}}, {}, 'cohorts'), {})

    def test_actual_cohort_commands_clear_inheritance_and_roll_back_conflicts(self):
        from django.http import JsonResponse
        from curriculum_api.catalogue.api import cohort_commands
        from curriculum_api.catalogue.infrastructure.hierarchy_writes import update_cohort_fields
        from curriculum_api.catalogue.domain.holiday_identity import AmbiguousHolidayIdentity
        from curriculum_api.catalogue.tests.test_holiday_boundary_no_db import request

        def cohort(*args):
            return query("SELECT * FROM curriculum.cohorts WHERE cohort_id='C'")[0]

        for duplicate_create in (False, True):
            for conflict in (False, True):
                with self.subTest(duplicate_create=duplicate_create, conflict=conflict):
                    query("UPDATE curriculum.cohorts SET calendar_country_code='SA', observe_public_holidays=false, weekend_days_mode='override', weekend_days='{}' WHERE cohort_id='C'")
                    before = cohort()
                    captured = []

                    def write_rows(table, where, params, values):
                        # The real helper filters nullable fields; only the SQL
                        # transport is restricted to this synthetic table's columns.
                        kept = {k:v for k,v in values.items() if k in (*FIELDS, 'updated_at')}
                        query('UPDATE curriculum.cohorts SET ' + ', '.join('"' + k + '"=%s' for k in kept) + ' WHERE ' + where,
                              [*kept.values(), *params])
                        captured.append(cohort())
                        if conflict:
                            raise AmbiguousHolidayIdentity('Synthetic conflict after write')
                        return [cohort()]

                    def write(ident, fields, allow_null_columns):
                        self.assertNotIn('calendar_policy', allow_null_columns)
                        return update_cohort_fields(ident, fields, allow_null_columns,
                            COHORT_AUTHORING_DETAILS_TABLE='cohorts', clean_str=lambda v:str(v or ''),
                            datetime=datetime, fetch_cohort_row=cohort, update_authoring_rows=write_rows)

                    operation = (cohort_commands.create_curriculum_cohort if duplicate_create
                                 else cohort_commands.curriculum_cohort_detail)
                    caps = {k:Mock() for k,p in inspect.signature(operation).parameters.items()
                            if p.kind == p.KEYWORD_ONLY}
                    caps.update(connection_alias='default', COHORT_AUTHORING_DETAILS_TABLE='cohorts', JsonResponse=JsonResponse,
                        transaction=transaction, policy_write=runtime.policy_write, update_cohort_fields=write,
                        json_body=lambda r:{'calendarPolicy':None}, json_error=lambda m,**kw:JsonResponse({'error':m}, status=kw.get('status',400)),
                        clean_str=lambda v:str(v or ''), normalise=lambda v:str(v or '').lower(),
                        format_date=lambda v:'', parse_json_value=lambda v,d:d, parse_notes_id_list=lambda v:list(v or []),
                        parse_int=lambda v,d:d, parse_epa_months=lambda v:None, payload_epa_months=lambda *a:None,
                        payload_apprenticeship_end_override=lambda *a:None, apprenticeship_end_override_sent=lambda p:False,
                        title_case_status=lambda *a:'active', resolve_cohort_row=cohort, fetch_cohort_row=cohort,
                        curriculum_name_only_patch=lambda p:False, requested_expected_revision=lambda *a:None,
                        cohort_rename_bindings=lambda:(RuntimeError, Mock()), cohort_record_revision=lambda *a:'synthetic',
                        require_fields=lambda *a:[], canonical_programme_id=lambda *a:'P', unique_cohort_id=lambda *a:'C',
                        archived_authoring_ids=lambda *a:set(), cohort_authoring_detail_rows=lambda:[{'cohortId':'C'}],
                        curriculum_cohort_from_authoring_detail=lambda row:row)
                    caps = {k:v for k,v in caps.items() if k in inspect.signature(operation).parameters}
                    result = (operation({'name':'C','programme':'P','calendarPolicy':None}, **caps) if duplicate_create
                              else operation(request('PATCH'), 'C', **caps))
                    self.assertEqual(result.status_code, 409 if conflict else 200)
                    self.assertEqual(len(captured), 1)
                    self.assertEqual({k:captured[0][k] for k in FIELDS}, INHERIT)
                    self.assertEqual(cohort() if conflict else {k:cohort()[k] for k in FIELDS}, before if conflict else INHERIT)

    def test_cohort_serializer_invokes_normalized_projection_and_reports_failure(self):
        from curriculum_api.catalogue.infrastructure.cohort_calendar_composition import serialize_cohort_authoring_detail
        row = query("SELECT * FROM curriculum.cohorts WHERE cohort_id='C'")[0]
        value = serialize_cohort_authoring_detail(row, [])
        self.assertIsNone(value['calendarPolicy'])
        self.assertEqual(value['calendarError'], '')
        self.assertIsNone(row['calendar_country_code'])
        with patch.object(reads, 'calendar_countries', side_effect=CalendarReferenceUnavailable('Reference unavailable')):
            failed = serialize_cohort_authoring_detail(row, [])
        self.assertEqual(failed['calendarError'], 'Reference unavailable')
        self.assertIsNone(failed['calendarPolicy']['country'])

    def test_unsupported_stored_country_can_only_be_corrected_explicitly(self):
        query("UPDATE curriculum.modules SET calendar_country_code='XX', observe_public_holidays=false WHERE module_catalogue_id='M'")
        with self.assertRaises(ValueError):
            runtime.module_policy(self.module())
        update = runtime.policy_write({'calendarPolicy': {'country':'GB'}}, self.module(), 'modules')
        self.assertEqual(update, {'calendar_country_code':'GB'})

    def test_parent_values_resolve_independently_and_empty_parent_override_survives(self):
        query("UPDATE curriculum.cohorts SET calendar_country_code='SA', observe_public_holidays=false, weekend_days_mode='override', weekend_days='{}' WHERE cohort_id='C'")
        policy = runtime.module_policy(self.module())
        self.assertEqual((policy['country'],policy['observePublicHolidays'],policy['weekendDays']), ('SA',False,[]))
        query("UPDATE curriculum.modules SET calendar_country_code='GB' WHERE module_catalogue_id='M'")
        policy = runtime.module_policy(self.module())
        self.assertEqual((policy['country'],policy['observePublicHolidays'],policy['weekendDays']), ('GB',False,['Sunday']))

    def test_reference_failure_or_empty_result_blocks_configuration_writes(self):
        before = self.module()
        with patch.object(reads, 'fetch_all', side_effect=RuntimeError('secret-bearing-detail')):
            with self.assertRaises(CalendarReferenceUnavailable) as error:
                reads.calendar_countries()
            self.assertNotIn('secret-bearing-detail', str(error.exception))
        with patch.object(reads, 'fetch_all', return_value=[]):
            with self.assertRaises(CalendarReferenceUnavailable):
                runtime.policy_write({'calendarPolicy':None}, before, 'modules')
        self.assertEqual(self.module(), before)

    def test_rejected_policy_and_explicit_transaction_rollback_preserve_row(self):
        before = self.module()
        with self.assertRaises(ValueError), transaction.atomic():
            self.persist('modules', 'module_catalogue_id', {'module_catalogue_id':'M','observe_public_holidays':False})
            runtime.policy_write({'calendarPolicy':{'country':'XY'}}, self.module(), 'modules')
        self.assertEqual(self.module(), before)

    def test_private_closure_save_is_blocked_before_any_sql(self):
        before = self.module()
        with CaptureQueriesContext(connection) as queries, self.assertRaisesRegex(ValueError, 'private'):
            runtime.policy_write({'calendarPolicy':{'manualHolidays':[{'label':'Private'}]}}, before, 'modules')
        # At most the reference read, never a write or provisioning operation.
        self.assertTrue(all(q['sql'].lower().startswith('select ') for q in queries))
        self.assertEqual(self.module(), before)

    def test_status_projection_does_not_download_snapshots_or_change_status_contract(self):
        stamp = datetime.now(timezone.utc)
        query('INSERT INTO curriculum.country_holiday_calendars VALUES (%s,%s,%s,%s,%s)', ['SA',2030,stamp,'',json.dumps([{'id':'synthetic'}])])
        with CaptureQueriesContext(connection) as queries:
            statuses = reads.calendar_status_rows()
        self.assertEqual(statuses, [dict(country='SA',year=2030,fetchedAt=stamp.isoformat(),due=False,expired=False,count=1,message='')])
        self.assertIn('jsonb_array_length', queries[0]['sql'])
        self.assertNotIn('SELECT *', queries[0]['sql'])

    def test_existing_country_get_contract_and_permission_boundary(self):
        from curriculum_api.catalogue.api import calendar_endpoints
        from curriculum_api.catalogue.tests.test_holiday_boundary_no_db import request
        self.assertEqual(calendar_endpoints.country_calendars(request('GET')).status_code, 401)
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='learner')):
            self.assertEqual(calendar_endpoints.country_calendars(request('GET')).status_code, 403)
        with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='staff')):
            self.assertEqual(calendar_endpoints.country_calendars(request('DELETE')).status_code, 405)
            response = calendar_endpoints.country_calendars(request('GET'))
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertEqual(set(body), {'countries','calendars'})
        self.assertEqual(body['countries'][0]['label'], 'Synthetic Kingdom')
        self.assertEqual(body['calendars'], [])
