"""Studio relationship contracts; no database or storage is used."""
import json
from copy import deepcopy
from unittest.mock import patch
from django.test import SimpleTestCase
from . import weekly_presentation as presentation

MODULE = 'MOD-KBC-PMP-M01-SMR'
WEEK = 'PHYSICAL-WEEK-02'
PARENT = 'M01-W02-P01'


def row(cid, role, *, module=MODULE, week=WEEK, parent=PARENT, key=None, **metadata):
    return {'id': cid, 'module_catalogue_id': module, 'week_id': week,
            'type': 'reading' if role in {'point_reading', 'extended_reading', 'chapter_reading'} else 'podcast',
            'title': 'Same misleading title', 'presentation': {'legacySettings': json.dumps({
                'source_content_type': role, 'parent_activity_id': parent,
                'sourceMaterialKey': key or f'{parent}-{"READING" if role == "point_reading" else "AUDIOBOOK"}', **metadata})}}


class StudioReadingRelationshipsTests(SimpleTestCase):
    def test_additional_point_destination_is_separate_from_direct_reading_links_in_each_copy(self):
        for module in presentation.STAKEHOLDER_MODULES:
            audio = row('A', None, module=module, pointNumber=1,
                        bookNarrationAssetId='PMP/M1W02P01/detail',
                        sourceReadingComponentIds=['COMP-'+PARENT+'-EXTENDED-READING'])
            reading = row('R', 'point_reading', module=module)
            relation = self.resolve([audio, reading], module)['A']
            self.assertEqual(relation['readingIds'], [])
            self.assertEqual(relation['status'], 'unmatched')
            self.assertEqual(relation['additionalPointReadingRoomIds'], ['R'])
            with patch.object(presentation.canonical_learning, 'query', return_value=[audio, reading]):
                tab = presentation.weekly_presentation(module, WEEK, ['A', 'R'])
                studio = presentation.weekly_presentation(module, WEEK, ['A', 'R'], studio=True)
                unassigned = presentation.weekly_presentation(module, WEEK, ['A'], studio=True)
            self.assertNotIn('additionalPointReadingRoomIds', tab['A'])
            self.assertEqual(studio['A']['sourceReadingComponentIds'], [])
            self.assertEqual(studio['A']['additionalPointReadingRoomIds'], ['R'])
            self.assertNotIn('additionalPointReadingRoomIds', unassigned['A'])

    def test_point_destination_requires_corroborating_source_ownership_and_unique_assigned_reading(self):
        meta = dict(pointNumber=1, bookNarrationAssetId='PMP/M1W02P01/detail',
                    sourceReadingComponentIds=['COMP-'+PARENT+'-EXTENDED-READING'])
        for changes in ({'pointNumber': 2}, {'pointNumber': True}, {'bookNarrationAssetId': 'PMP/M1W03P01/detail'},
                        {'sourceReadingComponentIds': ['COMP-M01-W02-SHARED-READING']},
                        {'sourceReadingComponentIds': []}, {'sourceReadingComponentIds': ['OTHER']},
                        {'sourceReadingComponentIds': ['COMP-'+PARENT+'-EXTENDED-READING', 'COMP-M01-W02-P02-EXTENDED-READING']}):
            audio = row('A', None, **{**meta, **changes})
            self.assertNotIn('additionalPointReadingRoomIds', self.resolve([audio, row('R', 'point_reading')])['A'])
        audio = row('A', None, **meta)
        for readings in ([], [row('R', 'point_reading', module='OTHER')], [row('R', 'point_reading', week='OTHER')],
                         [row('R', 'point_reading', navigationOnly=True)],
                         [row('R', 'point_reading'), row('R2', 'point_reading')]):
            self.assertNotIn('additionalPointReadingRoomIds', self.resolve([audio, *readings])['A'])
        extended = row('EXT', 'extended_reading', key=PARENT+'-EXTENDED-READING')
        result = self.resolve([audio, row('R', 'point_reading'), extended])['A']
        self.assertEqual(result['readingIds'], ['EXT'])
        self.assertNotIn('additionalPointReadingRoomIds', result)
        weekly = row('A', 'podcast', **meta)
        self.assertNotIn('additionalPointReadingRoomIds', self.resolve([weekly, row('R', 'point_reading')])['A'])

    def resolve(self, rows, module=MODULE):
        return presentation.studio_reading_relationships(rows, module, WEEK)

    def test_singular_shared_reading_reference_resolves_only_to_this_copys_assigned_id(self):
        for module in presentation.STAKEHOLDER_MODULES:
            for encode in (lambda x: x, json.dumps, lambda x: json.dumps(json.dumps(x))):
                reading = row('LOCAL-SHARED', 'shared_chapter_reading', module=module, parent='M01-W01', key='M01-W01-SHARED-READING')
                reading['type'] = 'reading'
                audio = row('LOCAL-AUDIO', 'audiobook', module=module, parent='M01-W01', key='M01-W01-SHARED-AUDIOBOOK',
                            readingSourceId='COMP-M01-W01-SHARED-READING')
                for item in (reading, audio):
                    item['presentation']['legacySettings'] = encode(json.loads(item['presentation']['legacySettings']))
                self.assertEqual(self.resolve([reading, audio], module)['LOCAL-AUDIO']['readingIds'], ['LOCAL-SHARED'])
                foreign = {**reading, 'module_catalogue_id': 'OTHER', 'id': 'COMP-M01-W01-SHARED-READING'}
                self.assertEqual(self.resolve([foreign, audio], module)['LOCAL-AUDIO']['readingIds'], [])
                self.assertEqual(self.resolve([{**reading, 'week_id': 'OTHER'}, audio], module)['LOCAL-AUDIO']['readingIds'], [])

    def test_singular_reference_does_not_replace_missing_extended_reading_with_point_reading(self):
        audio = row('A', 'audiobook', readingSourceId='COMP-'+PARENT+'-EXTENDED-READING')
        self.assertEqual(self.resolve([row('R', 'point_reading'), audio])['A']['readingIds'], [])
        extended = row('E', 'extended_reading', key=PARENT+'-EXTENDED-READING')
        self.assertEqual(self.resolve([extended, {**extended, 'id': 'DUP'}, audio])['A']['status'], 'ambiguous')

    def test_explicit_list_wins_over_singular_reference_including_clear_or_invalid_value(self):
        for value in ([], 'R', [None], ['MISSING']):
            audio = row('A', 'audiobook', readingSourceId='R', sourceReadingComponentIds=value)
            self.assertEqual(self.resolve([row('R', 'point_reading'), audio])['A']['readingIds'], [])
        for value in (None, [], {}, '', 123):
            audio = row('A', 'audiobook', readingSourceId=value)
            self.assertEqual(self.resolve([row('R', 'point_reading'), audio])['A']['readingIds'], [])

    def test_direct_singular_reference_is_studio_only_and_does_not_change_weekly_podcast(self):
        audio = row('A', 'audiobook')
        audio['presentation'] = {'readingSourceId': 'R', 'source_content_type': 'audiobook'}
        with patch.object(presentation.canonical_learning, 'query', return_value=[row('R', 'point_reading'), audio]) as query:
            tab = presentation.weekly_presentation(MODULE, WEEK, ['R', 'A'])
            self.assertNotIn("'readingSourceId'", query.call_args.args[0])
            studio = presentation.weekly_presentation(MODULE, WEEK, ['R', 'A'], studio=True)
            self.assertIn("'readingSourceId'", query.call_args.args[0])
            unassigned = presentation.weekly_presentation(MODULE, WEEK, ['A'], studio=True)
        self.assertNotIn('sourceReadingComponentIds', tab['A'])
        self.assertEqual(studio['A']['sourceReadingComponentIds'], ['R'])
        self.assertEqual(unassigned['A']['sourceReadingComponentIds'], [])
        weekly = row('WEEKLY', 'podcast', readingSourceId='R')
        self.assertEqual(self.resolve([row('R', 'point_reading'), weekly])['WEEKLY']['status'], 'weekly')

    def test_verified_parent_pair_in_every_copy_and_teaching_week(self):
        for module in presentation.STAKEHOLDER_MODULES:
            for week in range(1, 15):
                parent = f'M01-W{week:02d}-P01'
                for encode in (lambda x: x, json.dumps, lambda x: json.dumps(json.dumps(x))):
                    reading = row('PHYSICAL-READ', 'point_reading', module=module, parent=parent)
                    audio = row('PHYSICAL-AUDIO', 'audiobook', module=module, parent=parent)
                    for item in (reading, audio):
                        item['presentation']['legacySettings'] = encode(json.loads(item['presentation']['legacySettings']))
                    with self.subTest(module=module, week=week):
                        self.assertEqual(self.resolve([audio, reading], module)['PHYSICAL-AUDIO']['readingIds'], ['PHYSICAL-READ'])

    def test_same_point_does_not_link_every_reading_or_guess_by_title(self):
        reading = row('READ', 'point_reading')
        extended = row('EXT', 'extended_reading', key=PARENT+'-EXTENDED-READING')
        audio = row('AUDIO', 'audiobook')
        self.assertEqual(self.resolve([extended, audio, reading])['AUDIO']['readingIds'], ['READ'])
        self.assertEqual(self.resolve([extended, audio])['AUDIO']['readingIds'], [])
        duplicate = row('READ2', 'point_reading')
        self.assertEqual(self.resolve([reading, duplicate, audio])['AUDIO']['status'], 'ambiguous')

    def test_verified_point_companion_suffix_but_not_shared_week_audiobook(self):
        reading = row('R', 'point_reading')
        companion = row('A', 'audiobook', key=PARENT+'-AUDIOBOOK-COMPANION')
        self.assertEqual(self.resolve([reading, companion])['A']['readingIds'], ['R'])
        shared = row('SHARED', 'audiobook', parent='M01-W02', key='M01-W02-SHARED-AUDIOBOOK')
        self.assertEqual(self.resolve([reading, shared])['SHARED']['readingIds'], [])

    def test_source_references_remap_only_to_unique_assigned_reading_in_copy(self):
        reading = row('COPIED-READ', 'point_reading')
        audio = row('LIBRARY', None, bookNarrationAssetId='PMP/M1W02P01', publicationBatch='alice-george-library-20261005',
                    pointNumber=1, sourceReadingComponentIds=['COMP-'+PARENT+'-READING'])
        self.assertEqual(self.resolve([audio, reading])['LIBRARY']['readingIds'], ['COPIED-READ'])
        self.assertEqual(self.resolve([audio, reading, row('DUPLICATE', 'point_reading')])['LIBRARY']['status'], 'ambiguous')
        self.assertEqual(self.resolve([audio])['LIBRARY']['readingIds'], [])

    def test_physical_references_allow_multiple_specific_readings_and_recordings(self):
        readings = [row('R1', 'point_reading'), row('R2', 'extended_reading', key=PARENT+'-EXTENDED-READING')]
        audios = [row('A1', None, sourceReadingComponentIds=['R1', 'R2', 'R1']), row('A2', None, sourceReadingComponentIds=['R1'])]
        links = self.resolve(readings+audios)
        self.assertEqual(links['A1']['readingIds'], ['R1', 'R2'])
        self.assertEqual(links['A2']['readingIds'], ['R1'])

    def test_missing_references_are_not_substituted_with_other_point_readings(self):
        reading = row('R', 'point_reading')
        for refs in (['ABSENT'], [], 'R', [None]):
            audio = row('A', 'audiobook', sourceReadingComponentIds=refs)
            self.assertEqual(self.resolve([reading, audio])['A']['readingIds'], [])
        partial = row('A', None, sourceReadingComponentIds=['R', 'ABSENT'])
        self.assertEqual(self.resolve([reading, partial])['A'], {'readingIds': ['R'], 'status': 'partial', 'unresolvedReferences': ['ABSENT']})

    def test_asset_batch_and_point_number_are_not_reading_evidence(self):
        audio = row('A', None, bookNarrationAssetId='PMP/M1W02P01', publicationBatch='alice-george-library-20261005', pointNumber=1)
        self.assertEqual(self.resolve([row('R', 'point_reading'), audio])['A']['readingIds'], [])

    def test_malformed_source_roles_do_not_crash_or_infer_a_relationship(self):
        reading = row('R', 'point_reading')
        audio = row('A', 'audiobook')
        audio['presentation'] = {'source_content_type': [], 'bookNarrationAssetId': 'asset'}
        reading['presentation'] = {'source_content_type': {}, 'sourceMaterialKey': PARENT+'-READING'}
        self.assertEqual(self.resolve([reading, audio])['A']['readingIds'], [])

    def test_scope_types_source_identity_and_weekly_podcast_are_preserved(self):
        audio = row('A', 'audiobook')
        for reading in (row('R', 'point_reading', module='OTHER'), row('R', 'point_reading', week='OTHER'),
                        row('R', 'point_reading', parent='M01-W02-P02'), row('R', 'point_reading', canonical_component_id='CONFLICT'),
                        row('R', 'point_reading', navigationOnly=True)):
            self.assertEqual(self.resolve([reading, audio])['A']['readingIds'], [])
        weekly = row('PODCAST', 'podcast', sourceReadingComponentIds=['R'])
        self.assertEqual(self.resolve([row('R', 'point_reading'), weekly])['PODCAST']['status'], 'weekly')
        self.assertEqual(self.resolve([audio], 'OTHER'), {})

    def test_projection_changes_only_studio_relationship_and_never_tab_or_source_rows(self):
        rows = [row('R', 'point_reading'), row('A', 'audiobook')]
        before = deepcopy(rows)
        with patch.object(presentation.canonical_learning, 'query', return_value=rows):
            tab = presentation.weekly_presentation(MODULE, WEEK, ['A', 'R'])
            studio = presentation.weekly_presentation(MODULE, WEEK, ['A', 'R'], studio=True)
            unassigned = presentation.weekly_presentation(MODULE, WEEK, ['A'], studio=True)
        self.assertNotIn('sourceReadingComponentIds', tab['A'])
        self.assertEqual(studio['A']['sourceReadingComponentIds'], ['R'])
        self.assertEqual(unassigned['A']['sourceReadingComponentIds'], [])
        self.assertEqual(rows, before)
        self.assertEqual({k:v for k,v in studio['A'].items() if k not in {'studio', 'sourceReadingComponentIds'}}, tab['A'])
