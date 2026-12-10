"""One applied KSB source per programme, named the same everywhere.

The programme's ``standard_ref``/``standard_version`` pair is the only
authority. KSB profiles are retired (their tables are gone), and a programme
name never assigns a source -- not a profile listing it, and not a standard
whose title happens to match it.
"""
from curriculum_api.catalogue.tests.parity.composition_test_support import composition_fixture
from contextlib import ExitStack
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from curriculum_api import views


ST0845 = {
    'id': 'st0845-v1-1', 'code': 'ST0845', 'version': '1.1', 'name': 'Project controls professional',
    'ksbs': [{'code': 'K1', 'type': 'knowledge'}, {'code': 'S1', 'type': 'skill'}],
}
ST0310 = {
    'id': 'st0310-v1-5', 'code': 'ST0310', 'version': '1.5', 'name': 'Associate project manager',
    'ksbs': [{'code': 'K1', 'type': 'knowledge'}],
}
STANDARDS = {'st0845-v1-1': ST0845, 'st0310-v1-5': ST0310}

ARCHIVED_EMPTY = {
    'id': 'KSBP-EMPTY', 'ksb_profile_id': 'KSBP-EMPTY', 'name': 'Empty KSB profile', 'is_active': False,
    'programme_ids': ['PROG-PCP-L6', 'Project Controls Professional Level 6', 'PROG-BARE', 'Bare Programme'],
    'ksb_items': [],
}
ACTIVE_BESPOKE = {
    'id': 'KSBP-BESPOKE', 'ksb_profile_id': 'KSBP-BESPOKE', 'name': 'Bespoke data profile', 'is_active': True,
    'programme_ids': ['PROG-BESPOKE', 'Bespoke Programme', 'Named Only Programme'],
    'ksb_items': [{'type': 'K', 'code': '1'}, {'type': 'S', 'code': '1'}, {'type': 'B', 'code': '1'}],
}
PROFILES = [ARCHIVED_EMPTY, ACTIVE_BESPOKE]


def find_standard(identifier):
    return STANDARDS.get(str(identifier or '').lower())


def config(programme_id, name, source=''):
    from curriculum_api.ksb_mapping_placement import standard_reference
    reference, version = standard_reference(source)
    return {'standard_ref': reference, 'standard_version': version, 'programme_id': programme_id, 'name': name, 'ksb_profile_source_id': source,
            'is_active': True, 'is_archived': False, 'status': 'active'}


def build(configs):
    with ExitStack() as stack:
        for name, value in (
            ('free_programme_fetch_all', []),
            ('cohort_authoring_detail_rows', []),
            ('active_learner_programme_counts', ({}, {})),
            ('programme_learner_ksb_progress', {}),
            ('programme_component_ksb_mapping_count', 0),
            ('authoring_programme_structure_counts', ({}, {})),
        ):
            stack.enter_context(composition_fixture(views, name, return_value=value))
        stack.enter_context(composition_fixture(views, 'find_skills_england_standard', side_effect=find_standard))
        return {item['sourceId']: item for item in views.build_programmes(configs)}


class StoredSourceReaderTests(SimpleTestCase):
    def test_reads_every_stored_form(self):
        self.assertEqual(views.programme_config_ksb_source({'standard_ref': 'ST0845', 'standard_version': '1.1'}), ('standard', 'st0845-v1-1'))
        self.assertEqual(views.programme_config_ksb_source({'ksb_profile_source_id': 'profile:KSBP-1'}), ('', ''))
        self.assertEqual(views.programme_config_ksb_source({'ksb_profile_source_id': 'KSBP-1'}), ('', ''))
        self.assertEqual(views.programme_config_ksb_source({'ksb_profile_source_id': ''}), ('', ''))
        self.assertEqual(views.programme_config_ksb_source(None), ('', ''))

    def test_row_reader_delegates_to_it(self):
        rows = [config('PROG-PCP-L6', 'Project Controls Professional Level 6', 'standard:st0845-v1-1')]
        with composition_fixture(views, 'get_program_config_rows', return_value=rows):
            self.assertEqual(views.programme_row_ksb_source('PROG-PCP-L6'), ('standard', 'st0845-v1-1'))
            self.assertEqual(views.programme_row_ksb_source('Project Controls Professional Level 6'), ('standard', 'st0845-v1-1'))
            self.assertEqual(views.programme_row_ksb_source('PROG-UNKNOWN'), ('', ''))


class ProgrammeCardLabelTests(SimpleTestCase):
    def test_canonical_pair_without_legacy_column_supplies_source_and_total(self):
        row = config('PROG-PCP-L6', 'Project Controls Professional Level 6', 'standard:st0845-v1-1')
        row.pop('ksb_profile_source_id')
        card = build([row])['PROG-PCP-L6']
        self.assertEqual(card['ksbProfileSourceId'], 'standard:st0845-v1-1')
        self.assertEqual(card['ksbTotal'], 2)
        self.assertEqual(card['standard'], 'Project controls professional')

    def test_canonical_pair_overrides_stale_legacy_source(self):
        row = config('PROG-PCP-L6', 'Project Controls Professional Level 6', 'standard:st0845-v1-1')
        row['ksb_profile_source_id'] = 'standard:st0310-v1-5'
        card = build([row])['PROG-PCP-L6']
        self.assertEqual(card['ksbProfileSourceId'], 'standard:st0845-v1-1')
        self.assertEqual(card['ksbTotal'], 2)

    def test_missing_or_incomplete_pair_does_not_assign_a_source(self):
        for pair in ({}, {'standard_ref': 'ST0845'}, {'standard_version': '1.1'}):
            with self.subTest(pair=pair):
                row = {'programme_id': 'PROG-BARE', 'name': 'Bare Programme', **pair}
                card = build([row])['PROG-BARE']
                self.assertEqual(card['ksbProfileSourceId'], '')
                self.assertEqual(card['ksbTotal'], 0)

    def test_the_card_names_the_applied_standard_not_an_archived_profile(self):
        programmes = build([config('PROG-PCP-L6', 'Project Controls Professional Level 6', 'standard:st0845-v1-1')])
        card = programmes['PROG-PCP-L6']
        self.assertEqual(card['standard'], 'Project controls professional')
        self.assertEqual(card['ksbProfileSourceId'], 'standard:st0845-v1-1')
        self.assertEqual(card['ksbTotal'], 2)

    def test_retired_profile_cannot_supply_programme_totals(self):
        programmes = build([config('PROG-BESPOKE', 'Bespoke Programme', 'KSBP-BESPOKE')])
        self.assertEqual(programmes['PROG-BESPOKE']['standard'], 'Bespoke Programme')
        self.assertEqual(programmes['PROG-BESPOKE']['ksbTotal'], 0)

    def test_with_nothing_stored_an_archived_profile_does_not_name_the_programme(self):
        programmes = build([config('PROG-BARE', 'Bare Programme'), config('PROG-NAMED', 'Named Only Programme')])
        self.assertEqual(programmes['PROG-BARE']['standard'], 'Bare Programme')
        self.assertEqual(programmes['PROG-BARE']['ksbTotal'], 0)
        self.assertEqual(programmes['PROG-NAMED']['standard'], 'Named Only Programme')

    def test_changing_the_applied_source_changes_the_label(self):
        name = 'Project Controls Professional Level 6'
        before = build([config('PROG-PCP-L6', name, 'standard:st0310-v1-5')])['PROG-PCP-L6']
        after_standard = build([config('PROG-PCP-L6', name, 'standard:st0845-v1-1')])['PROG-PCP-L6']
        after_profile = build([config('PROG-PCP-L6', name, 'KSBP-BESPOKE')])['PROG-PCP-L6']
        unapplied = build([config('PROG-PCP-L6', name, '')])['PROG-PCP-L6']
        self.assertEqual(
            [before['standard'], after_standard['standard'], after_profile['standard'], unapplied['standard']],
            ['Associate project manager', 'Project controls professional', name, name],
        )
        self.assertEqual([before['ksbTotal'], after_standard['ksbTotal'], after_profile['ksbTotal'], unapplied['ksbTotal']], [1, 2, 0, 0])

    def test_an_unknown_standard_falls_back_to_the_programme_name(self):
        programmes = build([config('PROG-ODD', 'Odd Programme', 'standard:st9999-v1-0')])
        self.assertEqual(programmes['PROG-ODD']['standard'], 'Odd Programme')


class CoverageSourceTests(SimpleTestCase):
    def infer(self, stored, programme_name):
        module_rows = [{'programme_name': programme_name, 'programme_id': 'PROG-X'}]
        with composition_fixture(views, 'programme_row_ksb_source', return_value=stored):
            return views.infer_source_from_scope(module_rows, 'programme', 'PROG-X')

    def test_the_stored_standard_decides_coverage(self):
        self.assertEqual(
            self.infer(('standard', 'st0845-v1-1'), 'Bespoke Programme'),
            ('standard', 'st0845-v1-1', 'programme'),
        )

    def test_with_nothing_stored_a_programme_name_assigns_no_source(self):
        # Neither a profile listing the name nor a standard titled like it.
        self.assertEqual(self.infer(('', ''), 'Named Only Programme'), ('', '', ''))
        self.assertEqual(self.infer(('', ''), 'Project controls professional'), ('', '', ''))


class AchievementSourceTests(SimpleTestCase):
    def projection(self, stored, items):
        payload = {'coverage': {'items': items, 'components': [], 'modules': []}, 'assignedLearners': [], 'consumptionSources': {'progress': []}}
        request = RequestFactory().get('/curriculum_api/curriculum/programmes/PROG-PCP-L6/ksb-achievement/')
        with composition_fixture(views, 'programme_achievement_inputs', return_value=(payload, None)), \
             composition_fixture(views, 'programme_row_ksb_source', return_value=stored), \
             composition_fixture(views, 'find_skills_england_standard', side_effect=find_standard), \
             composition_fixture(views, 'get_ksb_profile_rows', return_value=PROFILES):
            projection, error = views._achievement_projection(request, 'PROG-PCP-L6')
        self.assertIsNone(error)
        return projection['appliedSource']

    def test_achievement_names_the_standard_the_card_names(self):
        source = self.projection(('standard', 'st0845-v1-1'), [
            {'code': 'K1', 'source_type': 'standard', 'source_id': 'st0845-v1-1'},
            {'code': 'K9', 'source_type': 'framework', 'source_id': 'KSBP-EMPTY'},
        ])
        card = build([config('PROG-PCP-L6', 'Project Controls Professional Level 6', 'standard:st0845-v1-1')])['PROG-PCP-L6']
        self.assertEqual(source['id'], 'st0845-v1-1')
        self.assertEqual(source['label'], 'Project controls professional (ST0845 v1.1)')
        self.assertTrue(source['label'].startswith(card['standard']))
        self.assertEqual(source['definitionCount'], 1)

    def test_achievement_names_an_active_manual_profile(self):
        source = self.projection(('framework', 'KSBP-BESPOKE'), [
            {'code': 'K1', 'source_type': 'framework', 'source_id': 'KSBP-BESPOKE'},
        ])
        self.assertEqual((source['type'], source['id'], source['label']), ('framework', 'KSBP-BESPOKE', 'Bespoke data profile'))

    def test_achievement_fails_closed_when_no_canonical_standard_is_stored(self):
        payload = {'coverage': {'items': [
            {'code': 'K1', 'source_type': 'framework', 'source_id': 'KSBP-EMPTY'},
        ], 'components': [], 'modules': []}, 'assignedLearners': [], 'consumptionSources': {'progress': []}}
        request = RequestFactory().get('/curriculum_api/curriculum/programmes/PROG-PCP-L6/ksb-achievement/')
        with composition_fixture(views, 'programme_achievement_inputs', return_value=(payload, None)), \
             composition_fixture(views, 'programme_row_ksb_source', return_value=('', '')):
            projection, error = views._achievement_projection(request, 'PROG-PCP-L6')
        self.assertIsNone(projection)
        self.assertEqual(error, (
            'KSB achievement is unavailable until this programme has a standard with defined outcomes.', 409,
        ))
