"""Explicit book requests use authorized instructional text, not podcast blurbs."""
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, override_settings

from . import integration
from .text import INPUT_RECIPE
from .ranking import question_focus
from ..tests import toolset


QUESTION = ("Compare the lessons from The Green Dashboard case study with the project "
    "performance monitoring principles in this week's book chapter. Cite both sources separately.")


@override_settings(STUDIO_KNOWLEDGE_MODE='hybrid', STUDIO_KNOWLEDGE_NAMESPACE='synthetic',
    STUDIO_KNOWLEDGE_QUERY_PROFILE='')
class BookChapterRetrievalTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch('learner_api.canonical_learning.query', return_value=[{'enrolment_id': 7, 'learner_type': 'commercial'}]))
        self.enterContext(patch('learner_api.studio_scope.assigned_component_ids', return_value=['book', 'case', 'podcast']))
        self.tools = toolset()
        self.tools.context.update(learningPoints=[], _teachingOnly=True)
        self.tools.context['activities'] = [
            dict(id='book', title='Monitoring Performance and Managing Change', type='reading',
                available=True, isQuiz=False, weeklyRole='chapter_reading'),
            dict(id='case', title='Week 09 - The Green Dashboard', type='reading',
                available=True, isQuiz=False, sourceContentType='case_reading'),
            dict(id='podcast', title='Narrated Section of the Book', type='audio',
                available=True, isQuiz=False, weeklyRole='podcast')]
        self.profile = dict(provider='openai', model='text-embedding-3-small', dimensions=1536,
            model_revision='synthetic', input_recipe_sha256='\\x' + INPUT_RECIPE.hex())
        self.sources = [self.source('blurb', 'podcast', 'description'),
            self.source('case-text', 'case', 'readingContent'),
            self.source('book-text', 'book', 'readingContent')]
        self.ranked = [self.hit(s) for s in self.sources]
        self.store = Mock()
        # Simulate the source SQL's assigned-component restriction. The real
        # read-only replay separately exercises its revision/approval predicates.
        self.store.rows.side_effect = lambda sql, params: [
            s for s in self.sources if s['component_id'] in params[1]]
        self.files = Mock()
        self.files.stamp.return_value = 'current'
        self.provider = Mock(provider='openai', model='text-embedding-3-small', dims=1536,
            revision='synthetic')
        self.provider.embed.return_value = ([[1.0] + [0.0] * 1535], 12)
        self.factory = Mock(return_value=self.provider)
        self.retriever = integration.HybridRetriever(self.tools, self.store, self.files, self.factory)

    def source(self, sid, component, field):
        return dict(id=sid, component_id=component, field_locator=field, resolver_kind='inline',
            canonical_key=sid, extraction_coverage={'text': 1}, storage_stamp='current',
            query_profile=self.profile)

    @staticmethod
    def hit(source):
        return dict(source_id=source['id'], component_id=source['component_id'],
            canonical_key=source['canonical_key'], locator_kind='field', page_start=None,
            section_path=source['field_locator'], text=('Synthetic evidence '+source['id']+'. The Green Dashboard lessons '
                'compare project performance monitoring principles with the book chapter. The podcast transcript '
                'explains which learning resources are available.'),
            context_complete=True)

    def run_search(self, question=QUESTION, ranking=None, **scope):
        def rank(store, params, approved, *args, **kwargs):
            return [r for r in self.ranked if r['source_id'] in approved], []
        with patch('learner_api.canonical_learning.require_profile', return_value={
                'id': 7, 'learner_type': 'commercial'}), patch.object(
                integration, 'retrieve', side_effect=ranking or rank) as retrieve:
            result = self.retriever.search(question, **scope)
        self.files.read.assert_not_called()
        return result, retrieve

    def test_book_and_case_get_separate_verified_citations_not_podcast_description(self):
        result, retrieve = self.run_search()
        self.assertEqual([s['componentId'] for s in result['sources']], ['book', 'case'])
        self.assertEqual([s['id'] for s in result['sources']], ['S1', 'S2'])
        self.assertEqual([s['reference'] for s in result['sources']], ['Reading', 'Reading'])
        for source in result['sources']:
            self.assertEqual(source['action']['componentId'], source['componentId'])
        self.assertNotIn('blurb', retrieve.call_args.args[2])
        self.factory.assert_not_called()

    @override_settings(STUDIO_KNOWLEDGE_QUERY_PROFILE='synthetic-profile')
    def test_crowded_out_chapter_uses_same_authorized_scope_and_single_query_vector(self):
        def rank(store, params, approved, *args, **kwargs):
            sid = 'book-text' if approved == ['book-text'] else 'case-text'
            return [r for r in self.ranked if r['source_id'] == sid], []
        result, retrieve = self.run_search(ranking=rank)
        self.assertEqual([s['componentId'] for s in result['sources']], ['book', 'case'])
        self.assertEqual(retrieve.call_count, 2)
        first, second = retrieve.call_args_list
        self.assertEqual(first.args[1], second.args[1])
        self.assertEqual(second.args[2], ['book-text'])
        self.assertIs(first.args[5], second.args[5])
        self.provider.embed.assert_called_once_with([question_focus(QUESTION)])

    def test_unavailable_or_component_excluded_book_is_not_added(self):
        for available, scope in ((False, {}), (True, {'component_id': 'case'})):
            with self.subTest(available=available, scope=scope):
                self.tools.context['activities'][0]['available'] = available
                result, retrieve = self.run_search(**scope)
                self.assertEqual([s['componentId'] for s in result['sources']], ['case'])
                self.assertIn('requested_book_chapter_no_verified_excerpt', result['limitations'])
                retrieve.assert_called_once()
                self.assertNotIn('book', retrieve.call_args.args[1][1])

    def test_unapproved_book_cannot_be_rescued_by_preference(self):
        self.sources = self.sources[:2]  # No chapter returned by authorized SQL.
        result, retrieve = self.run_search()
        self.assertEqual([s['componentId'] for s in result['sources']], ['case'])
        self.assertIn('requested_book_chapter_no_verified_excerpt', result['limitations'])
        retrieve.assert_called_once()

    def test_changed_book_file_is_removed_and_not_reintroduced_by_fallback(self):
        self.sources[-1]['resolver_kind'] = 'curriculum_upload'
        self.files.stamp.return_value = 'changed'
        result, retrieve = self.run_search()
        self.assertEqual([s['componentId'] for s in result['sources']], ['case'])
        self.assertIn('document_changed_during_search', result['limitations'])
        self.assertIn('requested_book_chapter_no_verified_excerpt', result['limitations'])
        self.assertEqual(retrieve.call_count, 2)
        self.assertNotIn('book-text', retrieve.call_args.args[2])

    def test_actual_podcast_transcript_remains_eligible(self):
        self.sources.append(self.source('podcast-text', 'podcast', 'transcript'))
        self.ranked.append(self.hit(self.sources[-1]))
        result, _ = self.run_search('Compare the book chapter with the podcast transcript.')
        self.assertEqual(result['sources'][0]['componentId'], 'book')
        self.assertEqual(next(s['reference'] for s in result['sources']
            if s['componentId'] == 'podcast'), 'Transcript')

    def test_substantive_passages_precede_blurbs_without_removing_metadata(self):
        result, retrieve = self.run_search('What learning resources are available?')
        self.assertEqual([s['componentId'] for s in result['sources']], ['case', 'book', 'podcast'])
        self.assertEqual(result['sources'][-1]['reference'], 'Description')
        retrieve.assert_called_once()

    def test_authored_classification_identifies_book_not_title(self):
        activities = {a['id']: a for a in self.tools.context['activities']}
        activities['book'].pop('weeklyRole')
        activities['book']['sourceContentType'] = 'chapter_reading'
        activities['podcast']['weeklyRole'] = 'chapter_reading'
        self.assertEqual(integration.chapter_components(activities), {'book'})
        for question in (QUESTION, 'Explain the chapter text.', 'Summarize the full chapter.'):
            self.assertTrue(integration.requests_book_chapter(question))
        self.assertFalse(integration.requests_book_chapter('Play the narrated section of the book.'))

    def test_explicit_chapter_uses_best_answer_page_not_first_candidate(self):
        broad = self.hit(self.sources[-1])
        broad.update(text='The permit is discussed here. A different process allows changes.',rank=1)
        precise = {**broad,'locator_kind':'pdf_page','page_start':8,'page_end':8,
            'section_path':'pdf','text':'The permit allows entry to the designated work area.', 'rank':.8}
        self.ranked = [broad,precise]
        result, _ = self.run_search('What does the permit allow in the book chapter?')
        self.assertEqual(result['sources'][0]['reference'],'PDF page 8')
        self.assertEqual(result['sources'][0]['excerpt'],precise['text'])

    def test_single_chapter_request_cannot_be_answered_from_a_related_handout(self):
        result, retrieve = self.run_search('What does the book chapter establish?')
        self.assertEqual({s['componentId'] for s in result['sources']},{'book'})
        self.assertEqual(retrieve.call_args.args[2],['book-text'])
        self.sources = self.sources[:2]
        result, retrieve = self.run_search('What does the book chapter establish?')
        self.assertEqual(result['sources'],[])
        self.assertIn('requested_book_chapter_no_verified_excerpt',result['limitations'])
        retrieve.assert_not_called()
