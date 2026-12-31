"""A small edit to a large module stays a small save, without a database.

A save holds the module's row lock until it commits. On the normalised schema an
edit to one component compared every KSB mapping as changed, looked each one up
again (three reads per mapping), re-synced every component and repaired the whole
programme's links. Saves waiting behind it hit the statement timeout.
"""
from unittest.mock import MagicMock, Mock, patch

from django.test import SimpleTestCase

from curriculum_api import ksb_mapping_placement, learning_storage, views
from curriculum_api.catalogue.tests.parity.composition_test_support import composition_fixture
from curriculum_api.catalogue.tests.test_module_commands_boundary_no_db import fixture_scope, save_ports


def mapping(**changes):
    return {'id': 'NEW', 'component_id': 'C1', 'ksb_code': 'K1', 'source_type': 'standard',
            'source_id': 'st0596-v1-0', 'classification': 'main', 'weight': 20, 'weight_class': 'hard', 'status': 'active', **changes}


def stored_mapping(**changes):
    return mapping(**{'id': 'OLD', 'standard_ksb_id': 105, 'standard_source_id': 'st0596-v1-0',
                      'template_component_id': None, **changes})


class MappingSignatureTests(SimpleTestCase):
    def same(self, stored, new):
        return views.authoring_mapping_signature([stored]) == views.authoring_mapping_signature([new])

    def test_columns_only_the_table_fills_are_not_a_change(self):
        self.assertTrue(self.same(stored_mapping(), mapping(standard_ksb_id=None)))

    def test_every_authored_value_still_is(self):
        for change in ({'ksb_code': 'K2'}, {'source_id': 'st0612-v1-0'}, {'classification': 'secondary'},
                       {'weight': 25}, {'weight_class': 'soft'}):
            with self.subTest(change=change):
                self.assertFalse(self.same(stored_mapping(), mapping(**change)))


class Lookups:
    """Answers the resolver's reads and counts them."""

    def __init__(self, owners):
        self.owners, self.queries, self.rows = owners, [], []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.queries.append(sql)
        if 'id=ANY(%s)' in sql:
            self.rows = [(key, self.owners[key]) for key in params[0] if key in self.owners]
        elif 'WHERE id=%s' in sql:
            self.rows = [(self.owners[params[0]],)] if params[0] in self.owners else []
        elif 'select p.standard_ref,p.standard_version' in sql:
            self.rows = [('ST0596', '1.0')]
        else:
            self.rows = [({'K1': 101, 'K2': 102}[params[2]],)] if params[2] in ('K1', 'K2') else []

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class SharedLookupTests(SimpleTestCase):
    def setUp(self):
        self.lookups = Lookups({f'C{number}': 'MOD-A' for number in range(400)} | {'OTHER': 'MOD-B'})
        connection = MagicMock(vendor='postgresql')
        connection.cursor.return_value = self.lookups
        self.enterContext(patch.object(ksb_mapping_placement, 'connection', connection))

    def resolve(self, component, code='K1'):
        return ksb_mapping_placement.standard_ksb_id_for(
            ksb_code=code, module_catalogue_id='MOD-A', source_type='standard',
            source_id='st0596-v1-0', component_id=component)

    def test_the_reads_do_not_grow_with_the_mappings(self):
        payloads = [mapping(component_id=f'C{number}', ksb_code=code) for number in range(400) for code in ('K1', 'K2')]
        with ksb_mapping_placement.shared_lookups(payloads):
            found = [self.resolve(row['component_id'], row['ksb_code']) for row in payloads]
        self.assertEqual(found, [101, 102] * 400)
        # The components, the module's standard, and each of the two codes.
        self.assertEqual(len(self.lookups.queries), 4)

    def test_a_batch_refuses_what_a_single_mapping_refuses(self):
        payloads = [mapping(component_id=component) for component in ('C1', 'OTHER', 'MISSING')]
        with ksb_mapping_placement.shared_lookups(payloads):
            self.assertEqual([self.resolve(row['component_id']) for row in payloads], [101, None, None])
            self.assertIsNone(self.resolve('C1', 'K99'))

    def test_answers_are_forgotten_after_the_batch(self):
        with ksb_mapping_placement.shared_lookups([mapping(component_id='C1'), mapping(component_id='C2')]):
            self.assertEqual(self.resolve('C1'), 101)
        self.lookups.owners['C1'] = 'MOD-B'
        self.assertIsNone(self.resolve('C1'))


class LightSaveScopeTests(SimpleTestCase):
    """The module row on this schema names no programme, cohort or group."""

    def save(self, *, title='Module', mappings=()):
        calls = []
        module = {'module_catalogue_id': 'MOD-A', 'title': 'Module', 'status': 'active', 'programme_id': 'P'}
        components = [{'id': name, 'type': 'reading', 'title': name, 'status': 'active'} for name in ('COMP-1', 'COMP-2')]
        ports = save_ports(calls, module)
        ports['normalise_component_ksb_mappings'] = Mock(side_effect=lambda _module, _items, *, component_id, **_: (
            [], [mapping(component_id=component_id, standard_ksb_id=None)]))
        with fixture_scope(False, ports) as (stack, events):
            stack.enter_context(composition_fixture(learning_storage, 'refresh_totals', return_value=None))
            views.save_module_authoring_structure('MOD-A', {
                'title': title, 'programmeName': 'Synthetic',
                'weekStructure': [{'id': 'W1', 'components': [
                    {'id': row['id'], 'type': 'reading', 'title': row['title'], 'settings': {}} for row in components]}],
            }, light=True, write_changed_only=True, build_result=False,
                stored_rows={views.AUTHORING_MODULES_TABLE: [module], views.AUTHORING_COMPONENTS_TABLE: components,
                             views.AUTHORING_KSB_MAPPINGS_TABLE: list(mappings)},
                stored_structure={'catalogueId': 'MOD-A', 'weekStructure': []})
        synced = [name for call in calls if call[0] == 'sync-progress' for name in call[1][0]]
        return synced, any(call[0] == 'repair' for call in calls)

    def stored(self, **changes):
        return [stored_mapping(component_id='COMP-1'), stored_mapping(component_id='COMP-2', **changes)]

    def test_an_edit_that_changes_no_ksb_syncs_and_repairs_nothing(self):
        self.assertEqual(self.save(mappings=self.stored()), ([], False))

    def test_only_the_component_whose_ksbs_changed_is_synced(self):
        self.assertEqual(self.save(mappings=self.stored(weight=5)), (['COMP-2'], False))
        self.assertEqual(self.save(mappings=self.stored(status='inactive')), (['COMP-2'], False))

    def test_a_renamed_module_still_repairs_its_links(self):
        self.assertEqual(self.save(title='Renamed', mappings=self.stored()), ([], True))
