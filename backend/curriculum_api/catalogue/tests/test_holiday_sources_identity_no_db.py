"""Batch 2 policy and HTTP contracts on synthetic values and recording ports."""
from contextlib import contextmanager
import inspect
import json
from types import SimpleNamespace
from unittest import TestCase, mock

from django.http import JsonResponse
from curriculum_api.catalogue.domain import holiday_selection as policy
from curriculum_api.catalogue.application.cohort_calendar import serialize_holiday_row
from curriculum_api.catalogue.infrastructure import holiday_store, delivery_calendar_runtime
from curriculum_api.catalogue.api import cohort_commands
from curriculum_api.catalogue.tests.test_calendar_holidays_no_db import (
    OFFICIAL_ROW, LOCAL_ROW, Cursor, patched, ch,
)
from curriculum_api.catalogue.tests.test_holiday_boundary_no_db import (
    holiday_scope, request, response, views,
)


COUNTRY_ROW = ('country:shared', 'country_official', 'shared', 'Synthetic public day',
               *LOCAL_ROW[4:15], 'SA', 'SA:2026')


class HolidaySourcesIdentityTests(TestCase):
    @staticmethod
    def read_calendars(rows, excluded):
        from curriculum_api.catalogue.application.cohort_calendar import cohort_holiday_details
        from curriculum_api.catalogue.application.inherited_calendar import scheduling_holidays_from
        from curriculum_api.calendar_policy import apply_holiday_choices
        return (
            lambda: cohort_holiday_details(rows, excluded, '2026-01-01', '2026-12-31')['selectedHolidays'],
            lambda: scheduling_holidays_from(rows, '2026-01-01', excluded),
            lambda: apply_holiday_choices({'country': 'SA', 'excludedHolidayIds': excluded, 'manualHolidays': [],
                                           'observePublicHolidays': True}, rows),
        )

    def test_read_exclusions_reject_cross_source_identity_before_removing_holidays(self):
        rows = [ch._shape(LOCAL_ROW), {**ch._shape(COUNTRY_ROW), 'id': LOCAL_ROW[2]}]
        for calendar_rows in (rows, [serialize_holiday_row(row) for row in rows]):
            for read in self.read_calendars(calendar_rows, [LOCAL_ROW[2]]):
                with self.subTest(serialized=calendar_rows is not rows), self.assertRaises(policy.AmbiguousHolidayIdentity):
                    read()

    def test_read_exclusions_keep_unique_missing_and_duplicate_id_behavior(self):
        rows = [ch._shape(LOCAL_ROW), ch._shape(COUNTRY_ROW)]
        for read in self.read_calendars(rows, [LOCAL_ROW[2], LOCAL_ROW[2], 'unknown']):
            self.assertEqual([r['id'] for r in read()], [COUNTRY_ROW[2]])
        for index, read in enumerate(self.read_calendars(rows, [])):
            expected = [LOCAL_ROW[2], COUNTRY_ROW[2]] if index < 2 else [COUNTRY_ROW[2]]
            self.assertEqual([r['id'] for r in read()], expected)

    def test_duplicate_serialized_observations_remain_unambiguous(self):
        row = serialize_holiday_row(ch._shape(COUNTRY_ROW))
        self.assertEqual(policy.resolve_holiday_identity(row['id'], [row, dict(row)]), row)
        for read in self.read_calendars([row, dict(row)], [row['id']]):
            self.assertEqual(read(), [])

    def test_out_of_period_exclusions_still_have_nothing_to_remove(self):
        from curriculum_api.catalogue.application.cohort_calendar import cohort_holiday_details
        from curriculum_api.catalogue.application.inherited_calendar import scheduling_holidays_from
        rows = [ch._shape(LOCAL_ROW), {**ch._shape(COUNTRY_ROW), 'id': LOCAL_ROW[2]}]
        self.assertEqual(cohort_holiday_details(rows, [LOCAL_ROW[2]], '2027-01-01', '2027-12-31')['holidayIds'], [])
        self.assertEqual(scheduling_holidays_from(rows, '2027-01-01', [LOCAL_ROW[2]]), [])

    def test_empty_rows_keep_existing_cohort_and_schedule_read_behavior(self):
        from curriculum_api.catalogue.application.cohort_calendar import cohort_holiday_details
        from curriculum_api.catalogue.application.inherited_calendar import scheduling_holidays_from
        rows = [None, {}, ch._shape(LOCAL_ROW)]
        self.assertEqual(cohort_holiday_details(rows, [LOCAL_ROW[2]], '2026-01-01', '2026-12-31')['holidayIds'], [])
        self.assertEqual([r['id'] for r in scheduling_holidays_from(rows, '2026-01-01', [LOCAL_ROW[2]])], [None, None])

    def test_public_holiday_switch_never_reactivates_manual_closures(self):
        from curriculum_api.calendar_policy import apply_holiday_choices
        official = serialize_holiday_row(ch._shape(COUNTRY_ROW))
        manual = {'id': 'manual:one', 'source': 'authored', 'label': 'Synthetic closure'}
        choices = {'country': 'SA', 'excludedHolidayIds': [], 'manualHolidays': [manual], 'observePublicHolidays': False}
        self.assertEqual(apply_holiday_choices(choices, [official]), [])
        self.assertEqual(apply_holiday_choices(None, [official]), [])
        self.assertEqual(apply_holiday_choices({**choices, 'observePublicHolidays': True}, [official]), [official])
        self.assertEqual(choices['manualHolidays'], [manual])

    def test_read_conflicts_map_to_409_including_catalogue_projection_wrappers(self):
        from curriculum_api.middleware import SchemaNotProvisionedMiddleware
        from curriculum_api.catalogue.application.read_errors import CatalogueReadUnavailable
        conflict = policy.AmbiguousHolidayIdentity('Holiday identifier matches multiple sources. No changes were saved.')
        wrapped = CatalogueReadUnavailable('Cohort details are unavailable. Please retry.')
        wrapped.__cause__ = conflict
        for error in (conflict, wrapped):
            result = SchemaNotProvisionedMiddleware(lambda r: None).process_exception(request('GET'), error)
            self.assertEqual(result.status_code, 409)
            self.assertEqual(json.loads(result.content), {'error': str(conflict)})

    def test_unrelated_read_failure_keeps_503_and_sanitized_message(self):
        from curriculum_api.middleware import SchemaNotProvisionedMiddleware
        from curriculum_api.catalogue.application.read_errors import CatalogueReadUnavailable
        error = CatalogueReadUnavailable('Cohort details are unavailable. Please retry.')
        error.__cause__ = ValueError('synthetic internal diagnostic must stay private')
        result = SchemaNotProvisionedMiddleware(lambda r: None).process_exception(request('GET'), error)
        self.assertEqual(result.status_code, 503)
        self.assertEqual(json.loads(result.content), {'error': str(error), 'code': error.code})

    def test_all_sources_have_explicit_public_classification(self):
        for kind, expected in [('local', 'authored'), ('england_official', 'gov.uk'),
                               ('country_official', 'calendarific')]:
            with self.subTest(kind=kind):
                self.assertEqual(policy.holiday_row_source({'source_kind': kind, 'source': 'authored'}), expected)

    def test_ownership_metadata_survives_projection_without_leaking_internal_keys(self):
        for record in (LOCAL_ROW, OFFICIAL_ROW, COUNTRY_ROW):
            row = ch._shape(record)
            self.assertEqual([row[k] for k in ('calendar_holiday_id', 'source_kind', 'country_code', 'country_calendar_id')],
                             [record[0], record[1], record[15], record[16]])
            serialized = serialize_holiday_row(row)
            self.assertEqual(serialized['id'], record[2])
            self.assertFalse({'calendar_holiday_id', 'source_kind', 'country_code', 'country_calendar_id'} & serialized.keys())
        self.assertEqual(serialize_holiday_row(ch._shape(COUNTRY_ROW))['country'], 'SA')

    def test_country_dates_type_and_archive_read_guard_are_preserved(self):
        row = serialize_holiday_row(ch._shape(COUNTRY_ROW))
        self.assertEqual((row['startDate'], row['endDate'], row['type']), ('2026-11-02', '2026-11-03', 'Events'))
        cursor = Cursor([[(*COUNTRY_ROW, 1)]])
        with patched(cursor):
            ch.rows()
        sql, params = cursor.statements[0]
        self.assertIn('source_kind = %s and is_archived', sql)
        self.assertEqual(params, ['england_official', 'country_official'])

    def test_hidden_identity_collision_is_internal_and_blocks_only_public_resolution(self):
        cursor = Cursor([[(*LOCAL_ROW, 2)]])
        with patched(cursor):
            row, = ch.rows()
        self.assertTrue(row['_ambiguous_public_id'])
        self.assertNotIn('_ambiguous_public_id', serialize_holiday_row(row))
        with self.assertRaises(policy.AmbiguousHolidayIdentity):
            policy.resolve_holiday_identity(row['id'], [row])
        self.assertIs(policy.resolve_holiday_identity(row['calendar_holiday_id'], [row]), row)
        for read in self.read_calendars([row], [row['id']]):
            with self.assertRaises(policy.AmbiguousHolidayIdentity):
                read()

    def test_england_scope_excludes_global_and_gb_manual_rows(self):
        rows = [ch._shape(OFFICIAL_ROW), ch._shape(LOCAL_ROW), ch._shape(COUNTRY_ROW),
                {**ch._shape(LOCAL_ROW), 'id': 'gb', 'country_code': 'GB'},
                {**ch._shape(LOCAL_ROW), 'id': 'sa', 'country_code': 'SA'}]
        self.assertEqual([r['id'] for r in policy.england_calendar_rows(rows)], [OFFICIAL_ROW[2]])
        with mock.patch.object(delivery_calendar_runtime, 'apply_holiday_choices', side_effect=lambda p, r: r):
            self.assertEqual(delivery_calendar_runtime.policy_holidays({'country': 'GB'}, None, None, rows),
                             policy.england_calendar_rows(rows))

    def test_england_endpoint_applies_same_scope_before_serializing(self):
        from curriculum_api.catalogue.api import calendar_endpoints
        rows = [ch._shape(OFFICIAL_ROW), ch._shape(LOCAL_ROW), ch._shape(COUNTRY_ROW)]
        from curriculum_api.catalogue.tests.test_delivery_calendar_no_db import REFERENCE
        with mock.patch.object(calendar_endpoints, 'read_calendar_countries', return_value=REFERENCE), holiday_scope(False, [], values={'get_holiday_rows': mock.Mock(return_value=rows)}):
            result = inspect.unwrap(calendar_endpoints.country_calendars)(request('POST', {
                'country': 'GB', 'startDate': '2026-01-01', 'endDate': '2026-12-31'}))
        self.assertEqual([r['source'] for r in response(result)[1]['holidays']], ['gov.uk'])

    def test_existing_serialized_and_separate_table_sources_remain_supported(self):
        for row, expected in [({'source': 'calendarific'}, 'calendarific'), ({'holiday_date': '2026-01-01'}, 'gov.uk'),
                              ({'label': 'Local'}, 'authored')]:
            self.assertEqual(policy.holiday_row_source(row), expected)

    def test_identity_accepts_unambiguous_public_or_canonical_and_missing(self):
        row = ch._shape(LOCAL_ROW)
        self.assertIs(policy.resolve_holiday_identity(' 1113 ', [row]), row)
        self.assertIs(policy.resolve_holiday_identity('local:1113', [row]), row)
        self.assertIsNone(policy.resolve_holiday_identity('missing', [row]))

    def test_colliding_sources_and_canonical_aliases_never_have_implicit_precedence(self):
        first = {'id': 'same', 'calendar_holiday_id': 'local:same'}
        second = {'id': 'same', 'calendar_holiday_id': 'official:same'}
        for rows in ([first, second], [second, first], [first, {**second, 'id': 'local:same'}]):
            with self.subTest(rows=rows), self.assertRaises(policy.AmbiguousHolidayIdentity):
                policy.resolve_holiday_identity('same' if rows[-1]['id'] == 'same' else 'local:same', rows)

    def test_duplicate_observations_of_same_canonical_identity_are_not_ambiguous(self):
        row = ch._shape(LOCAL_ROW)
        self.assertEqual(policy.resolve_holiday_identity('1113', [row, dict(row)]), row)

    def test_official_country_and_england_writes_keep_405_contract(self):
        for record in (OFFICIAL_ROW, COUNTRY_ROW):
            for method in ('PATCH', 'DELETE'):
                with holiday_scope(False, []), mock.patch.object(ch, 'holiday_row', return_value=ch._shape(record)), \
                        mock.patch.object(ch, 'update_local') as update, mock.patch.object(ch, 'archive_local') as archive:
                    self.assertEqual(views.curriculum_holiday_detail(request(method), record[2]).status_code, 405)
                    update.assert_not_called()
                    archive.assert_not_called()

    def test_holiday_get_patch_delete_map_ambiguity_to_409_without_writes(self):
        rows = [{'id': 'shared', 'calendar_holiday_id': 'local:shared'},
                {'id': 'shared', 'calendar_holiday_id': 'country:shared'}]
        for method in ('GET', 'PATCH', 'DELETE'):
            events = []
            with holiday_scope(False, events, values={'get_holiday_rows': mock.Mock(return_value=rows)}), \
                    mock.patch.object(ch, 'holiday_row', side_effect=policy.AmbiguousHolidayIdentity('Ambiguous')):
                self.assertEqual(views.curriculum_holiday_detail(request(method), 'shared').status_code, 409)
            self.assertEqual(events, [])

    def test_choice_ambiguity_is_detected_before_any_delete(self):
        cursor = Cursor([[], [('shared', 'local:shared'), ('shared', 'country:shared')]])
        with patched(cursor), mock.patch.object(ch, 'in_use', return_value=True), \
                self.assertRaises(policy.AmbiguousHolidayIdentity):
            ch.store_cohort_choices({'cohort_id': 'C', 'holiday_ids': ['shared']}, [])
        self.assertTrue(all(sql.startswith('select ') for sql, _ in cursor.statements))

    def test_unsent_ambiguous_list_keeps_canonical_relationship(self):
        cursor = Cursor([[('C', 'shared', 'include', 'country:shared')]])
        row = {'cohort_id': 'C'}
        with patched(cursor), mock.patch.object(ch, 'in_use', return_value=True):
            ch.store_cohort_choices({'excluded_holiday_ids': []}, [row])
        self.assertEqual([p for s, p in cursor.statements if s.startswith('insert ')], [['C', 'country:shared', 'include']])
        self.assertEqual(row['holiday_ids'], ['shared'])

    def test_cohort_create_conflict_rolls_back_before_409(self):
        events = []
        @contextmanager
        def atomic(**kwargs):
            events.append('begin')
            try:
                yield
            except policy.AmbiguousHolidayIdentity:
                events.append('rollback')
                raise
            else:
                events.append('commit')
        caps = {k: mock.Mock() for k in inspect.signature(cohort_commands.create_curriculum_cohort).parameters if k != 'payload'}
        caps.update(transaction=SimpleNamespace(atomic=atomic), require_fields=lambda p, fields: [],
                    clean_str=lambda v: str(v or ''), canonical_programme_id=lambda *a: 'P',
                    unique_cohort_id=lambda *a: 'C', format_date=lambda v: str(v or ''),
                    parse_notes_id_list=lambda v: list(v or []), archived_authoring_ids=lambda *a: set(),
                    cohort_authoring_detail_rows=lambda: [], JsonResponse=JsonResponse,
                    json_error=lambda message, **kw: (events.append('response'), JsonResponse({'error': message}, **kw))[1],
                    persist_cohort_authoring_detail=mock.Mock(side_effect=policy.AmbiguousHolidayIdentity('Ambiguous')))
        result = cohort_commands.create_curriculum_cohort({'name': 'C', 'programme': 'P', 'endDate': '2026-12-31'}, **caps)
        self.assertEqual(result.status_code, 409)
        self.assertEqual(events, ['begin', 'rollback', 'response'])
        caps['invalidate_curriculum_cache'].assert_not_called()

    def test_domain_imports_do_not_depend_on_django_sql_or_api(self):
        import ast
        from pathlib import Path
        from curriculum_api.catalogue.domain import holiday_identity
        tree = ast.parse(Path(holiday_identity.__file__).read_text())
        imports = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        self.assertEqual(set(imports), {'curriculum_api.catalogue.domain.read_contracts',
                                       'curriculum_api.catalogue.domain.values'})
        for name in ('AmbiguousHolidayIdentity', 'resolve_holiday_identity', 'england_calendar_rows', 'holiday_row_source'):
            self.assertIs(getattr(policy, name), getattr(holiday_identity, name))
