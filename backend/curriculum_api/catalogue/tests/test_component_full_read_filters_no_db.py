"""PERF-02A: the full component read narrows in SQL only when asked to.

``types`` and ``component_ids`` used to be applied in Python after every
component of the modules (settings included) had been read. Unfiltered, the
read must stay the very call -- and memo key -- the structure reader makes.
"""
import unittest

from curriculum_api.catalogue.application import component_catalogue
from curriculum_api.catalogue.infrastructure import component_reads


def _fake_fetch_all(log, pages):
    def fetch(table, where='', params=None, order_sql=None, **kwargs):
        log.append((table, where, list(params or []), order_sql, kwargs))
        return pages.pop(0) if pages else []
    return fetch


class LiveComponentRowsPagedFilters(unittest.TestCase):
    def test_unfiltered_call_is_the_original_two_argument_call(self):
        calls = []
        component_reads.live_component_rows_paged(
            ['M2', ' M1 ', 'M2'], 'display_order, id',
            _live_component_rows_paged=lambda *args: calls.append(args) or [],
        )
        self.assertEqual(calls, [(('M1', 'M2'), 'display_order, id')])

    def test_filters_are_normalised_and_forwarded(self):
        calls = []
        component_reads.live_component_rows_paged(
            ['M1'], 'display_order, id', types=['Live-Session', 'video'], component_ids=[' C2', 'C1', 'C2'],
            _live_component_rows_paged=lambda *args: calls.append(args) or [],
        )
        self.assertEqual(calls, [(('M1',), 'display_order, id', ('live_session', 'video'), ('C1', 'C2'))])

    def _read(self, vendor, **filters):
        log = []
        component_reads._live_component_rows_paged(
            ('M1',), 'display_order, id', filters.get('types', ()), filters.get('component_ids', ()),
            AUTHORING_COMPONENTS_TABLE='components', COMPONENT_FULL_READ_PAGE_ROWS=2000,
            archive_live_sql=lambda: 'live', authoring_fetch_all=_fake_fetch_all(log, []),
            database_vendor=lambda: vendor,
        )
        return log[0]

    def test_postgres_statement_carries_both_filters(self):
        _, where, params, _, _ = self._read('postgresql', types=('live_session',), component_ids=('C1',))
        self.assertIn('(module_catalogue_id in (%s))', where)
        self.assertIn('(id in (%s))', where)
        self.assertIn('btrim', where)
        self.assertEqual(params, ['M1', 'C1', 'live_session'])

    def test_unfiltered_statement_is_unchanged(self):
        _, where, params, order_sql, _ = self._read('postgresql')
        self.assertEqual(where, '(module_catalogue_id in (%s)) and (live)')
        self.assertEqual(params, ['M1'])
        self.assertEqual(order_sql, 'display_order, id limit 2000 offset 0')

    def test_sqlite_leaves_the_type_filter_to_python(self):
        _, where, params, _, _ = self._read('sqlite', types=('live_session',))
        self.assertNotIn('btrim', where)
        self.assertEqual(params, ['M1'])


class ComponentBuilderRowsComponentIds(unittest.TestCase):
    def _builder(self, rows, log, reader_calls):
        def response(row, modules, weeks, mappings):
            return {'id': row['id'], 'type': row.get('type'), 'ksbMappings': mappings.get(str(row['id']), [])}

        def fetch(table, where='', params=None, *args, **kwargs):
            log.append((table, where, list(params or [])))
            if table == 'mappings':
                return [{'component_id': 'C1', 'id': 'K1'}, {'component_id': 'C2', 'id': 'K2'}]
            return []

        def reader(ids, order_sql, **filters):
            reader_calls.append((ids, order_sql, filters))
            return list(rows)

        return dict(
            AUTHORING_KSB_MAPPINGS_TABLE='mappings', AUTHORING_MODULES_TABLE='modules', AUTHORING_WEEKS_TABLE='weeks',
            active_component_rows=lambda r: r, active_mapping_rows=lambda r: r, active_week_rows=lambda r: r,
            authoring_fetch_all=fetch, component_builder_response=response,
            ensure_module_authoring_tables=lambda: None, live_component_rows_paged=reader,
            mappings_with_inferred_sources=lambda mappings, modules: mappings,
        )

    def test_component_ids_keep_one_row_and_only_its_mappings(self):
        log, reader_calls = [], []
        rows = [{'id': 'C1', 'type': 'video'}, {'id': 'C2', 'type': 'video'}]
        result = component_catalogue._component_builder_rows(
            ['M1'], component_ids=('C1',), **self._builder(rows, log, reader_calls))
        self.assertEqual([row['id'] for row in result], ['C1'])
        self.assertEqual(result[0]['ksbMappings'], [{'component_id': 'C1', 'id': 'K1'}])
        self.assertEqual(reader_calls, [(['M1'], 'display_order, id', {'component_ids': ('C1',)})])
        mapping_reads = [entry for entry in log if entry[0] == 'mappings']
        self.assertEqual(mapping_reads, [('mappings', 'module_catalogue_id in (%s) and component_id = any(%s)', ['M1', ['C1']])])

    def test_no_filters_reads_exactly_as_before(self):
        log, reader_calls = [], []
        rows = [{'id': 'C1', 'type': 'video'}, {'id': 'C2', 'type': 'quiz'}]
        result = component_catalogue._component_builder_rows(['M1'], **self._builder(rows, log, reader_calls))
        self.assertEqual(sorted(row['id'] for row in result), ['C1', 'C2'])
        self.assertEqual(reader_calls, [(['M1'], 'display_order, id', {})])
        self.assertIn(('mappings', 'module_catalogue_id in (%s)', ['M1']), log)

    def test_types_still_filtered_in_python_and_sent_to_sql(self):
        log, reader_calls = [], []
        rows = [{'id': 'C1', 'type': 'video'}, {'id': 'C2', 'type': 'quiz'}]
        result = component_catalogue._component_builder_rows(
            ['M1'], component_types=('video',), **self._builder(rows, log, reader_calls))
        self.assertEqual([row['id'] for row in result], ['C1'])
        self.assertEqual(reader_calls, [(['M1'], 'display_order, id', {'types': ('video',)})])


if __name__ == '__main__':
    unittest.main()
