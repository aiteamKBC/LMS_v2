"""KSB mapping writes against the new ksb_mappings constraints, without a database.

ksb_mappings on the normalised schema: standard_ksb_id NOT NULL (FK
ksb_standard_definitions) and weight > 0. Pins that a mapping's own standard picks its
ksb_standard_definitions row before the module's profile does, and that the component
builder refuses a weightless mapping instead of failing at the insert.
"""
from curriculum_api.catalogue.tests.parity.composition_test_support import composition_fixture
from unittest import mock

from django.test import SimpleTestCase

from curriculum_api import ksb_mapping_placement, views


class StandardReferenceTests(SimpleTestCase):
    def test_reads_the_standard_and_version_from_a_source_id(self):
        cases = {
            'st0596-v1-0': ('ST0596', '1.0'),
            'standard:st0845-v1-1': ('ST0845', '1.1'),
            'ST0612': ('ST0612', ''),
            'KSBP-20260610080934000011': ('', ''),
            '': ('', ''),
        }
        for source_id, expected in cases.items():
            self.assertEqual(ksb_mapping_placement.standard_reference(source_id), expected, source_id)


class FakeCursor:
    """Answers the lookups standard_ksb_id_for makes, recording each one."""

    def __init__(self, answers):
        self.answers, self.queries, self._next = answers, [], None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.queries.append((sql, list(params or [])))
        self._next = next((answer for match, answer in self.answers if match(sql, params or [])), None)

    def fetchone(self):
        return self._next

    def fetchall(self):
        return [self._next] if self._next else []


def standard_lookup(reference):
    return lambda sql, params: 'ksb_standard_definitions' in sql and params and params[0] == reference


class StandardKsbIdTests(SimpleTestCase):
    def _resolve(self, answers, **kwargs):
        cursor = FakeCursor(answers)
        connection = mock.MagicMock()
        connection.cursor.return_value = cursor
        with mock.patch.object(ksb_mapping_placement, 'connection', connection):
            return ksb_mapping_placement.standard_ksb_id_for(**kwargs), cursor.queries

    def test_cross_standard_mapping_is_refused(self):
        resolved, queries = self._resolve(
            [(standard_lookup('ST0596'), (596,)), (standard_lookup('ST0612'), (612,)),
             (lambda sql, params: 'from' in sql and 'modules' in sql, ('standard:st0612-v1-0', 'PROG-MM-L6'))],
            ksb_code='K1', module_catalogue_id='MOD-MM', source_type='standard', source_id='st0596-v1-0',
        )
        self.assertIsNone(resolved)
        self.assertTrue(any('modules' in sql for sql, _ in queries))

    def test_retired_framework_source_is_refused(self):
        resolved, queries = self._resolve(
            [(lambda sql, params: 'modules' in sql, ('standard:st0596-v1-0', 'PROG-ME-L4')),
             (standard_lookup('ST0596'), (596,))],
            ksb_code='K1', module_catalogue_id='MOD-ME', source_type='framework', source_id='KSBP-1',
        )
        self.assertIsNone(resolved)
        self.assertEqual(queries, [])

    def test_missing_official_code_never_falls_back_to_another_standard(self):
        resolved, _ = self._resolve(
            [(standard_lookup('ST0596'), None),
             (lambda sql, params: 'modules' in sql, ('standard:st0612-v1-0', 'PROG-MM-L6')),
             (standard_lookup('ST0612'), (612,))],
            ksb_code='K1', module_catalogue_id='MOD-MM', source_type='standard', source_id='st0596-v1-0',
        )
        self.assertIsNone(resolved)

    def test_exact_destination_standard_resolves_official_id(self):
        resolved, queries = self._resolve(
            [(lambda sql, params: 'select p.standard_ref,p.standard_version' in sql, ('ST0596','1.0')),
             (standard_lookup('ST0596'), (596,))],
            ksb_code='K1', module_catalogue_id='MOD-ME', source_type='standard', source_id='st0596-v1-0')
        self.assertEqual(resolved,596)
        self.assertEqual(queries[-1][1],['ST0596','1.0','K1'])


class ComponentBuilderWeightTests(SimpleTestCase):
    def test_a_weightless_mapping_is_refused_before_anything_is_written(self):
        mappings = [{'ksb_code': 'K1', 'weight': 40}, {'ksb_code': 'S2', 'weight': 0}]
        with composition_fixture(views, 'authoring_fetch_all', return_value=[]), \
             composition_fixture(views, 'component_context_for_payload', return_value=('MOD-1', 'WEEK-1', 1)), \
             composition_fixture(views, 'ensure_module_authoring_tables'), \
             composition_fixture(views, 'normalise_component_ksb_mappings', return_value=([], mappings)), \
             composition_fixture(views, 'authoring_upsert', side_effect=AssertionError('written')), \
             composition_fixture(views, 'authoring_bulk_upsert', side_effect=AssertionError('written')):
            with self.assertRaises(views.ModuleAuthoringValidationError) as raised:
                views.save_component_builder_payload({
                    'title': 'Intro', 'module': 'MOD-1', 'week': 'WEEK-1', 'type': 'reading',
                    'ksbMappings': [{'code': 'K1', 'weight': 40}, {'code': 'S2', 'weight': 0}],
                })
        self.assertEqual(raised.exception.errors, [
            {'path': 'ksbMappings.1.weight', 'message': 'S2: weight must be greater than zero.'},
        ])


class ComponentMappingIdentityTests(SimpleTestCase):
    """Incoming dev identity preservation through the extracted real owner."""

    def invoke(self, rows, mappings, *, module='M', component='C', cache=None):
        from curriculum_api.catalogue.infrastructure import component_composition as owner

        def payload(module_id, mapping, **options):
            return dict(mapping, module_catalogue_id=module_id,
                        component_id=options['component_id'])

        with mock.patch.object(owner, 'authoring_fetch_all', return_value=rows) as read, \
                mock.patch.object(owner, 'authoring_mapping_payload', side_effect=payload):
            result = owner.normalise_component_ksb_mappings(
                module, mappings, component_id=component, source_cache=cache)
        return result, read

    def test_existing_id_is_shared_by_json_and_projection_and_duplicates_stay_removed(self):
        mapping = dict(id='NEW', ksb_code=' k1 ', source_type='standard', source_id='ST', weight=10)
        rows = [dict(mapping, id='EXISTING', component_id='C', ksb_code='K1')]
        (items, projected), read = self.invoke(rows, [mapping, None, dict(mapping)])
        self.assertEqual([row['id'] for row in items], ['EXISTING'])
        self.assertEqual([row['id'] for row in projected], ['EXISTING'])
        self.assertEqual(mapping['id'], 'NEW')
        read.assert_called_once()
        self.assertEqual(read.call_args.args[1:], ('module_catalogue_id = %s', ['M']))
        self.assertEqual(read.call_args.kwargs['columns'],
                         ['id', 'component_id', 'ksb_code', 'source_type', 'source_id'])

    def test_shared_cache_covers_components_but_never_another_module(self):
        mapping = dict(id='NEW', ksb_code='K1', source_type='standard', source_id='ST', weight=10)
        rows = [dict(mapping, id='FIRST', component_id='C'),
                dict(mapping, id='SECOND', component_id='C2')]
        cache = {}
        self.invoke(rows, [mapping], cache=cache)
        (items, _), read = self.invoke([], [mapping], component='C2', cache=cache)
        self.assertEqual(items[0]['id'], 'SECOND')
        read.assert_not_called()
        (items, _), read = self.invoke([], [mapping], module='OTHER', cache=cache)
        self.assertEqual(items[0]['id'], 'NEW')
        read.assert_called_once()

    def test_different_source_or_component_and_blank_stored_ids_do_not_steal_identity(self):
        mapping = dict(id='NEW', ksb_code='K1', source_type='standard', source_id='ST', weight=10)
        for row in [dict(mapping, id='OTHER', source_id='OTHER', component_id='C'),
                    dict(mapping, id='OTHER', component_id='OTHER'),
                    dict(mapping, id='', component_id='C')]:
            with self.subTest(row=row):
                (items, projected), _ = self.invoke([row], [mapping])
                self.assertEqual(items[0]['id'], 'NEW')
                self.assertEqual(projected[0]['id'], 'NEW')

    def test_module_level_mappings_do_not_read_component_identity(self):
        mapping = dict(id='NEW', ksb_code='K1', source_type='standard', source_id='ST', weight=10)
        (items, _), read = self.invoke([], [mapping], component=None)
        self.assertEqual(items[0]['id'], 'NEW')
        read.assert_not_called()

    def test_empty_or_invalid_mappings_do_not_read_component_identity(self):
        result, read = self.invoke([], [None, {}, dict(id='NEW', ksb_code='')])
        self.assertEqual(result, ([], []))
        read.assert_not_called()
