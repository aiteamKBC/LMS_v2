"""Run directly with Python. One module's sessions, read fresh; real builders, in-memory rows, no Django."""
import ast
from curriculum_api.catalogue.tests.parity.current_entry_source import current_entry_tree
from curriculum_api.catalogue.domain.values import clean_str
from curriculum_api.catalogue.domain.delivery_identity import detail_is_archived
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2].parent))

NAMES = {'module_scoped_sessions', 'curriculum_sessions', 'build_sessions_from_authoring_modules',
         'cohort_selected_holidays_by_id', 'authored_calendar_snapshot'}


class ModuleScopedSessionTests(unittest.TestCase):
    def setUp(self):
        network = patch('socket.socket', side_effect=AssertionError('Network forbidden'))
        network.start()
        self.addCleanup(network.stop)
        self.modules = [
            {'module_catalogue_id': 'MOD-1', 'title': 'Data Foundations', 'status': 'published', 'cohort_id': 'COH-1',
             'group_id': 'GRP-1', 'session_start_time': '13:00', 'session_end_time': '15:00'},
            {'module_catalogue_id': 'MOD-2', 'title': 'Other module', 'status': 'published', 'cohort_id': 'COH-1',
             'group_id': 'GRP-1', 'session_start_time': '08:00', 'session_end_time': '10:00'},
        ]
        self.cohorts = [{'cohort_id': 'COH-1', 'start_date': '2026-09-01', 'excluded': ['HOL-UNTICKED'], 'status': 'active'}]
        self.groups = [{'group_id': 'GRP-1', 'session_start_time': '09:30', 'session_end_time': '11:30', 'status': 'active'}]
        self.holidays = [{'id': 'HOL-TICKED', 'date': '2026-09-16'}, {'id': 'HOL-UNTICKED', 'date': '2026-09-23'}]
        for row in self.holidays:
            row.update(calendar_holiday_id=row['id'], source_kind='england_official', country_code='GB')
        # Supply canonical storage ports; hydration and holiday eligibility run unchanged.
        from curriculum_api.catalogue.infrastructure import module_calendar
        from curriculum_api.catalogue.infrastructure import calendar_country_reads
        reference = {'GB': {'country_code': 'GB', 'country_name': 'United Kingdom',
                           'is_supported': True, 'default_weekend_days': ('Saturday', 'Sunday')}}
        def calendar_rows(sql, params):
            if 'FROM curriculum.modules ' in sql:
                rows, key = self.modules, 'module_catalogue_id'
            elif 'FROM curriculum.cohorts ' in sql:
                rows, key = self.cohorts, 'cohort_id'
            else:
                raise AssertionError('Unexpected calendar settings query: ' + sql)
            ids = params[0] if isinstance(params[0], list) else params
            return [{**row, 'calendar_country_code': 'GB', 'observe_public_holidays': True,
                     'weekend_days_mode': 'inherit', 'weekend_days': []}
                    for row in rows if row[key] in ids]
        for patcher in (
            patch.object(module_calendar, 'fetch_all', side_effect=calendar_rows),
            patch.object(module_calendar, 'calendar_countries', return_value=reference),
            patch.object(calendar_country_reads, 'calendar_countries', return_value=reference),
            patch.object(module_calendar.holiday_store, 'calendar_identity_rows', side_effect=lambda **kw: self.holidays),
            patch.object(module_calendar.holiday_store, 'module_decisions', return_value={}),
            patch.object(module_calendar, 'cohort_decisions', return_value={
                'COH-1': [{'calendar_holiday_id': 'HOL-UNTICKED', 'decision': 'exclude'}]}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.links = {
            'MOD-1': [{'date': day, 'weekId': f'W{i}', 'componentId': f'C{i}', 'startTime': '', 'durationMinutes': None}
                      for i, day in enumerate(['2026-09-09', '2026-09-16', '2026-09-23', ''])],
            'MOD-2': [{'date': '2026-09-10', 'weekId': 'W9', 'componentId': 'C9'}],
        }
        self.reads = []
        # The overview's sessions, served by the sessions-only build.
        self.overview = Mock(return_value=[
            {'moduleCatalogueId': 'LEGACY-1', 'moduleId': 'LEGACY-1', 'title': 'legacy'},
            {'moduleCatalogueId': 'MOD-9', 'moduleId': 'MOD-9', 'title': 'other'},
        ])
        self.calendar = Mock(return_value={'results': [{'id': 'calendar-session'}]})
        calendar_module = SimpleNamespace(calendar_sessions=self.calendar, build_calendar_snapshot=self.snapshot)
        module_patch = patch.dict(sys.modules, {'curriculum_api.delivery_dashboard': calendar_module})
        module_patch.start()
        self.addCleanup(module_patch.stop)
        from curriculum_api.catalogue.api import delivery_dashboard
        for name, value in (('calendar_sessions', self.calendar), ('build_calendar_snapshot', self.snapshot)):
            owner_patch = patch.object(delivery_dashboard, name, value)
            owner_patch.start()
            self.addCleanup(owner_patch.stop)
        self.n = dict(
            hydrate_module_calendars=module_calendar.hydrate_module_calendars,
            prepare_calendar_rows=calendar_country_reads.prepare_calendar_rows,
            clean_str=clean_str, detail_is_archived=detail_is_archived,
            __package__='curriculum_api', __name__='curriculum_api.views',
            date=date, SimpleNamespace=SimpleNamespace, require_GET=lambda view: view,
            AUTHORING_MODULES_TABLE='modules', COHORT_AUTHORING_DETAILS_TABLE='cohorts', GROUPS_TABLE='groups',
            authoring_fetch_all=self.fetch, get_holiday_rows_safe=lambda: self.holidays,
            programme_deleted_row=lambda row: bool((row or {}).get('deleted')),
            serialize_cohort_authoring_detail=lambda row, _holidays: {
                'cohortId': row['cohort_id'], 'startDate': row['start_date'], 'excludedHolidayIds': row['excluded'],
                'status': row['status'], 'deleted': row.get('deleted')},
            serialize_group_authoring_detail=lambda row: {
                'startTime': row['session_start_time'], 'endTime': row['session_end_time'], 'status': row['status']},
            scheduling_holidays_from=lambda rows, _start, excluded: [row for row in rows if row['id'] not in (excluded or [])],
            holiday_date_set=lambda rows: {date.fromisoformat(row['date']) for row in rows},
            # `**_context` absorbs the module/group/holiday rows the caller now
            # hands over so dating each week's primary live session costs no
            # extra round trip. The links themselves are this stub's answer.
            authoring_session_links_by_catalogue=lambda ids, **_context: {
                key: self.links.get(key, []) for key in ids
            },
            module_live_session_clock=lambda module, _start, _duration, booked=False, session_date='', group_row=None: (
                (group_row or {}).get('session_start_time') or '00:00', (group_row or {}).get('session_end_time') or '00:00', 120),
            parse_date=lambda value: date.fromisoformat(value) if value else None,
            parse_json_value=lambda value, default: value or default, format_date=lambda value: value or '',
            slugify=lambda value: str(value).lower().replace(' ', '-'),
            curriculum_results_response=lambda results, request=None: {'results': results},
            get_cached_sessions=self.overview,
            curriculum_visibility=lambda request: 'all' if request.GET.get('visibility') == 'all' else 'operational',
        )
        tree = current_entry_tree()
        nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in NAMES]
        self.assertEqual({node.name for node in nodes}, NAMES)
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'scoped-sessions', 'exec'), self.n)

    def fetch(self, table, where='', values=(), *args, **kwargs):
        self.reads.append((table, list(values)))
        rows = {'modules': self.modules, 'cohorts': self.cohorts, 'groups': self.groups}[table]
        key = {'modules': 'module_catalogue_id', 'cohorts': 'cohort_id', 'groups': 'group_id'}[table]
        return [row for row in rows if not where or row.get(key) in values]

    def snapshot(self, **scope):
        from curriculum_api.catalogue.application.calendar_queries import build_calendar_snapshot
        from curriculum_api.catalogue.infrastructure.calendar_rows import read_inputs
        def inputs(**kwargs):
            return read_inputs(**kwargs, authoring_fetch_all=self.fetch, modules_table='modules',
                groups_table='groups', cohorts_table='cohorts', module_fields=(),
                excluded_module_columns=(), group_order='group_id', cohort_order='cohort_id')
        def relationships(modules, groups, cohorts, holidays, include_archived=False):
            # Synthetic relationship port; real group inheritance is covered by
            # tests_delivery_calendar_projection inside the isolated Django suite.
            visible = lambda row: include_archived or row.get('status') != 'archived'
            cs = [dict(id=row['cohort_id'], startDate=row['start_date'], excludedHolidayIds=row['excluded']) for row in cohorts if visible(row)]
            gs = [dict(id=row['group_id'], startTime=row['session_start_time'], endTime=row['session_end_time']) for row in groups if visible(row)]
            for row in modules:
                if row['group_id'] not in {g['id'] for g in gs}:
                    gs.append(dict(id=row['group_id'], startTime=row['session_start_time'], endTime=row['session_end_time']))
            return cs, gs
        return build_calendar_snapshot(**scope, read_inputs=inputs, read_holidays=lambda: self.holidays,
            relationships=relationships, live_rows=lambda ids: ([], []),
            build_snapshot=self.n['authored_calendar_snapshot'],
            programme_deleted_row=self.n['programme_deleted_row'], clean_str=self.n['clean_str'])

    def get(self, **query):
        return self.n['curriculum_sessions'](SimpleNamespace(GET=query))

    def test_matches_what_the_overview_lists_for_the_module(self):
        # What the overview builds for every module, from the whole curriculum's inputs.
        everything = self.n['build_sessions_from_authoring_modules'](
            self.modules,
            self.n['cohort_selected_holidays_by_id']([{'id': 'COH-1', 'startDate': '2026-09-01', 'excludedHolidayIds': ['HOL-UNTICKED']}], self.holidays),
            groups_by_id={'GRP-1': {'session_start_time': '09:30', 'session_end_time': '11:30'}},
        )
        expected = [session for session in everything if session['moduleCatalogueId'] == 'MOD-1']
        self.assertEqual(self.get(module_catalogue_id='MOD-1')['results'], expected)

    def test_week_title_is_display_metadata_without_rewriting_the_component_or_session(self):
        self.links['MOD-1'][0]['title'] = 'Live Teams Session 1'
        before = self.get(module_catalogue_id='MOD-1')['results'][0]
        self.links['MOD-1'][0]['weekTitle'] = 'Pricing'
        after = self.get(module_catalogue_id='MOD-1')['results'][0]
        self.assertEqual(after['weekTitle'], 'Pricing')
        self.assertEqual(after['title'], 'Live Teams Session 1')
        self.assertEqual({**after, 'weekTitle': before['weekTitle']}, before)

    def test_dates_clock_and_holidays_come_from_the_modules_own_rows(self):
        sessions = self.get(module_catalogue_id='MOD-1')['results']
        # The undated component is a gap, never a date of our choosing.
        self.assertEqual([item['date'] for item in sessions], ['2026-09-09', '2026-09-16', '2026-09-23'])
        self.assertEqual({item['startTime'] for item in sessions}, {'09:30'})
        self.assertEqual([item['skippedHolidays'] for item in sessions], [[], ['2026-09-16'], []])
        self.assertEqual([item['componentId'] for item in sessions], ['C0', 'C1', 'C2'])
        # Only this module's rows were read, and never the cached overview.
        self.overview.assert_not_called()
        for table, values in self.reads:
            self.assertIn(values[0], {'MOD-1', 'COH-1', 'GRP-1'}, table)

    def test_archived_group_takes_the_clock_the_overview_rebuilds_it_with(self):
        self.groups[0]['status'] = 'archived'
        sessions = self.get(module_catalogue_id='MOD-1')['results']
        self.assertEqual({item['startTime'] for item in sessions}, {'13:00'})

    def test_archived_cohort_retains_the_modules_canonical_holiday_warning(self):
        # Approved merge rule: archiving the cohort does not clear the
        # effective module calendar or change any saved session date.
        self.cohorts[0]['status'] = 'archived'
        sessions = self.get(module_catalogue_id='MOD-1')['results']
        self.assertEqual([item['skippedHolidays'] for item in sessions], [[], ['2026-09-16'], []])
        self.assertEqual([item['date'] for item in sessions], ['2026-09-09', '2026-09-16', '2026-09-23'])

    def test_deleted_programme_module_delivers_nothing(self):
        self.modules[0]['deleted'] = True
        self.assertEqual(self.get(module_catalogue_id='MOD-1')['results'], [])

    def test_missing_module_stays_empty_and_all_visibility_keeps_scope(self):
        self.assertEqual(self.get(module_catalogue_id='LEGACY-1')['results'], [])
        self.assertEqual({r['moduleCatalogueId'] for r in self.get(module_catalogue_id='MOD-1', visibility='all')['results']}, {'MOD-1'})
        self.overview.assert_not_called()
        self.assertEqual(self.get(visibility='all')['results'], self.overview.return_value)
        self.calendar.assert_not_called()

    def test_operational_calendar_uses_the_focused_read_instead_of_the_overview(self):
        self.assertEqual(self.get(), {'results': [{'id': 'calendar-session'}]})
        self.calendar.assert_called_once()
        self.overview.assert_not_called()


if __name__ == '__main__':
    unittest.main()
