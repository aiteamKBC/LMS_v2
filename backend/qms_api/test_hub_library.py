"""Tests use a synthetic curriculum, with no database, storage or AI calls."""
import json
from unittest import TestCase
from unittest.mock import patch
from django.core.management.base import CommandError

from .hub_library import Library, build_library, index_lessons, teaching_context
from .models import HubMaterial
from .hub_retrieval import chunks, rank
from .management.commands.quality_library import Command


class LibraryTests(TestCase):
    def setUp(self):
        self.scope = dict(programme='p', module='m', week='w', component='c')
        self.row = dict(self.scope, type='assignment', config={'markingRubric': 'Check units'},
                        outcomes=['Explain the forecast'], mappings=[{'ksb_code': 'K1'}],
                        question='Saved question', answer='Private answer', blob_name='Private path')
        self.topic = dict(id='1', question='Calculate a forecast', instructions='Check the totals', resources=[])
        self.saved = {}
        manager = patch('qms_api.hub_library.HubMaterial.objects')
        self.db = manager.start()
        self.addCleanup(manager.stop)
        self.db.in_bulk.side_effect = lambda keys: {k: self.saved[k] for k in keys if k in self.saved}
        self.db.bulk_create.side_effect = lambda rows, **kw: self.saved.update({r.pk: r for r in rows})

    def test_private_fields_never_enter_library_and_changes_create_versions(self):
        library = Library(write=True)
        content, _ = library.load([(self.row, self.topic)])
        self.assertEqual({item['kind'] for item in content},
                         {'brief', 'instructions', 'learningOutcome', 'mappedKsb', 'rubric'})
        library.load([(dict(self.row, answer='Another learner'), self.topic)])
        self.assertEqual(len(self.saved), 1)
        self.assertEqual(library.counts['reused'], 1)
        library.load([(self.row, dict(self.topic, question='Edited'))])
        library.load([(self.row, dict(self.topic, id='2'))])
        for key in self.scope:
            library.load([(dict(self.row, **{key: 'different'}), self.topic)])
        self.assertEqual(len(self.saved), 7)
        for entry in self.saved.values():
            self.assertNotIn('Private', json.dumps(entry.content))
            self.assertNotIn('Saved question', json.dumps(entry.content))

    @patch('qms_api.hub_library.content_stamp')
    @patch('qms_api.hub_assignments.document_text')
    def test_file_reuse_replacement_and_unavailable(self, extract, stamp):
        self.topic['resources'] = [dict(fileName='Model answer.pdf',
                                        url='/curriculum_api/curriculum/uploads/m/c/file.pdf')]
        entries = [(self.row, self.topic)]
        stamp.return_value = 'etag-1'
        extract.return_value = 'Model answer V1'
        first = Library(write=True, read_files=True).load(entries)
        self.assertEqual(first, Library(read_files=True).load(entries))
        extract.assert_called_once()
        stamp.return_value = 'etag-2'
        extract.return_value = 'Model answer V2'
        updated, _ = Library(write=True, read_files=True).load(entries)
        self.assertIn('V2', updated[-1]['text'])
        stamp.return_value = None
        missing, errors = Library(read_files=True).load(entries)
        self.assertEqual(errors, ['modelSolution'])
        self.assertNotIn('Model answer', str(missing))
        stamp.side_effect = ['etag-3', 'etag-4']
        self.assertEqual(Library(write=True, read_files=True).load(entries)[1], ['modelSolution'])
        self.assertEqual(len(self.saved), 3)

    @patch('qms_api.hub_library.lms')
    def test_week_scoping_and_relevant_excerpts_only(self, read):
        read.return_value = [
            dict(self.scope, component=str(i), type='reading',
                 config=dict(readingContent='Other topic ' + str(i), teamsMeetingUrl='private'))
            for i in range(8)] + [dict(self.scope, type='live_session',
                                        config=dict(sessionPurpose='Forecast methods', teamsAttendees=['private']))]
        excerpts, _ = teaching_context(Library(), self.row, 'cutoff', [{'kind':'brief', 'text':'forecast'}])
        self.assertEqual(read.call_args.args[1][:4], ['cutoff', 'p', 'm', 'w'])
        self.assertEqual(excerpts[0]['text'], 'Forecast methods')
        self.assertEqual(len(excerpts), 6)
        self.assertNotIn('private', str(excerpts))
        self.db.bulk_create.assert_not_called()

    @patch('qms_api.hub_library.content_stamp')
    @patch('qms_api.hub_library.catalogue')
    def test_dry_run_avoids_storage_and_db_writes(self, catalogue, stamp):
        catalogue.return_value = [[dict(self.scope, type='powerpoint', config=dict(
            speakerNotes='Lecture', uploadedFileUrl='/curriculum_api/curriculum/uploads/m/c/slides.pptx'))]]
        result = build_library(Library(), 'p', 'm')
        self.assertEqual(result, {'programmes': 1, 'modules': 1, 'new': 1, 'unchecked': 1})
        stamp.assert_not_called()
        self.db.bulk_create.assert_not_called()
        with self.assertRaises(CommandError):
            Command().handle(programme='', module=None, all_programmes=False, apply=True, read_files=False)

    @patch('qms_api.hub_library.lms')
    def test_bulk_index_scopes_and_resumes_in_batches(self, read):
        read.side_effect = [[dict(last_id='first', available=3, added=2)],
                            [dict(last_id='second', available=2, added=0)],
                            [dict(last_id=None, available=0, added=0)]]
        self.assertEqual(index_lessons('p', 'm'), {'indexed': 2, 'reused': 3})
        self.assertEqual([call.args[1][-1] for call in read.call_args_list], ['', 'first', 'second'])
        for call in read.call_args_list:
            self.assertEqual(call.args[1][:2], ['p', 'm'])

    def test_bulk_lesson_matches_on_demand_text_and_ignores_external_links(self):
        self.saved['v1'] = HubMaterial(content={'authorText': ['<p>Topics &amp; skills</p>', None]})
        rec = dict(self.scope, type='reading', lesson_key='v1', config={
            'readingContent': '<p>Topics &amp; skills</p>', 'readingSource': 'File',
            'uploadedFileUrl': 'https://example.org/external.pdf'})
        library = Library()
        current = library.load([(rec, None)])
        self.assertEqual(current, ([dict(kind='reading', text='Topics & skills')], []))
        self.assertEqual(library.counts['reused'], 1)
        self.assertEqual(current, library.load([(dict(rec, lesson_key='v2'), None)]))
        self.assertEqual(library.counts['new'], 1)

    def test_first_batch_reused_only_if_exact_content_still_matches(self):
        row = dict(self.scope, type='video', config={'lessonContent': 'Initial lecture'})
        Library(write=True).load([(row, None)])
        library = Library()
        current = dict(row, lesson_key='current')
        library.load([(current, None)])
        updated = dict(current, lesson_key='updated', config={'lessonContent': 'Changed lecture'})
        self.assertEqual(library.load([(updated, None)])[0][0]['text'], 'Changed lecture')
        self.assertEqual(library.counts, {'new': 1, 'reused': 1})

    def test_semantic_bridge_without_a_literal_match_or_a_declared_link(self):
        concepts = [dict(code='K1', description='Budget forecasting and expenditure projections'),
                    dict(code='S2', description='Customer relationships')]
        query = [dict(kind='submission', text='Forecasting a budget')]
        passages = [dict(kind='reading', source=str(i), component=str(i), text=t, codes=set())
                    for i,t in enumerate(['Customer relationships', 'Expenditure projections'])]
        first = rank(passages, query, concepts, 'Customer relationships')[0]
        self.assertEqual(first['text'], 'Expenditure projections')
        self.assertEqual(first['via'], ['concept'])
        self.assertEqual(first['sharedKsb'], [])

    @patch('qms_api.hub_library.lms')
    def test_lesson_outline_is_separate_and_only_verified_edges_survive(self, read):
        lesson = dict(self.scope, component='slides', type='powerpoint', config={},
                      title='Operating expenses', mappings=[{'ksb_code':'K1'}, {'ksb_code':'S9'}])
        read.return_value = [lesson] + [
            dict(lesson, **{k:'different'}, component=k, title='Forbidden') for k in ('week','module','programme')]
        materials = [dict(kind='mappedKsb', text=code) for code in ('K1','S9')]
        catalogue = [dict(code='K1',description='Budgeting')]
        result, _ = teaching_context(Library(), self.row, 'cutoff', materials, catalogue=catalogue)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['kind'], 'lessonOutline')
        self.assertEqual(result[0]['text'], 'Operating expenses')
        self.assertEqual(result[0]['via'], ['graph'])
        self.assertEqual(result[0]['sharedKsb'], ['K1'])
        self.db.bulk_create.assert_not_called()

    def test_rank_fusion_is_stable_deduplicated_and_bounded(self):
        passages = [dict(kind='video', source=str(i), component=str(i), text=t, codes=c)
                    for i,(t,c) in enumerate([('Budget', set()), ('Budget forecast', {'K1'}),
                                               ('Budget forecast', set())])]
        query = [dict(kind='brief', text='Budget'), dict(kind='mappedKsb', text='K1')]
        concepts = [dict(code='K1', description='Budget forecast')]
        found = rank(passages, query, concepts, '')
        self.assertEqual(found, rank(passages, query, concepts, ''))
        self.assertEqual(len(found), 2)
        self.assertEqual(found[0]['source'], '1')
        self.assertEqual(found[0]['via'], ['lexical','concept','graph'])
        self.assertEqual(rank([], query, concepts, ''), [])
        text = 'word ' * 300 + 'long' * 800
        pieces = list(chunks(text))
        self.assertTrue(all(0 < len(p) <= 1200 for p in pieces))
        self.assertEqual(''.join(pieces).replace(' ', ''), text.replace(' ', ''))
