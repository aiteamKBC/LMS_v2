"""Question-driven retrieval regressions with synthetic, changeable evidence."""
from unittest.mock import Mock, patch
from django.test import SimpleTestCase, override_settings
from .ranking import question_focus, select_passages, evidence_gap, refinement_query
from .integration import HybridRetriever, named_case_activities
from ..tests import toolset


def hit(text, page=3, component='reading', rank=1, source='file', **values):
    return dict(source_id=source, component_id=component, canonical_key=source,
        locator_kind='pdf_page',page_start=page,page_end=page,section_path='pdf',
        text=text,rank=rank,**values)


class PassageRankingTests(SimpleTestCase):
    def test_requested_relationship_beats_scattered_matching_nouns(self):
        for subject,verb,object_ in [('permit','allows','entry'),('review','records','decisions')]:
            question=f'What does the {subject} {verb.rstrip("s")}?'
            broad=hit(f'The {subject} is discussed here. A different process {verb} changes.',rank=1)
            direct=hit(f'The {subject} {verb} {object_}.',page=8,rank=.8)
            self.assertIs(select_passages([broad,direct],question)[0],direct)

    def test_near_duplicate_readings_leave_room_for_a_distinct_answer_page(self):
        text=' '.join(f'The team records observation {i} before deciding the next action.' for i in range(30))
        one=hit(text,component='one')
        duplicate=hit('A reading introduction. '+text,component='two',rank=.99)
        distinct=hit('The team confirms the owner and review date before the next action.',page=9,rank=.8)
        self.assertEqual(select_passages([one,duplicate,distinct],'What does the team do before the next action?',limit=2),[one,distinct])

    def test_practice_answer_review_does_not_enter_the_context(self):
        practice=hit('Before reading the answers: these are original practice questions. 1. B. Approve the proposal.')
        teaching=hit('Approval requires a recorded decision by the delegated authority.',rank=.8)
        self.assertEqual(select_passages([practice,teaching],'Who approves the proposal?'),[teaching])

    def test_named_case_can_be_answered_by_an_owned_chapter_passage(self):
        from .integration import case_evidence_scope
        from .search import retrieve
        activities = {'case': {'title':'Harbourfield Procurement Decisions - case reading'},
            'chapter': {'title':'A chapter on examining assumptions'}}
        options = case_evidence_scope('In the Harbourfield case, what assumption needs confirmation?', activities)
        self.assertEqual(options, {'case_components':['case'], 'case_terms':['harbourfield']})
        store = Mock(); store.rows.return_value = []
        retrieve(store, [], ['approved-case','approved-chapter'], 'What assumption needs confirmation?', **options)
        sql, params = store.rows.call_args.args
        self.assertIn('t.text ~* pattern', sql)
        self.assertIn('EXISTS(SELECT 1 FROM owned a', sql)
        self.assertIn('s.indexed_revision_sha256=s.canonical_revision_sha256', sql)
        self.assertEqual(params[:3], [['approved-case','approved-chapter'],['case'],[r'\mharbourfield\M']])
        self.assertEqual(case_evidence_scope('Compare Harbourfield with the other case.',activities), {})

    def test_query_focus_keeps_scenario_constraints_and_substantive_citation_requests(self):
        question='In a project with limited funding, how should contingency be allocated?'
        self.assertEqual(question_focus(question),question)
        question='Explain the delay. Cite the evidence about supplier approval.'
        self.assertEqual(question_focus(question),question)

    def test_question_and_answer_sections_never_supply_teaching_evidence(self):
        quiz=hit('Knowledge check: choose one best answer. The capital allowance is 17.',rank=1)
        teaching=hit('An allowance must be approved before it can be spent.',rank=.8)
        self.assertEqual(select_passages([quiz,teaching],'What is the capital allowance?'),[teaching])

    def test_body_answer_beats_title_blurb_without_known_question_or_answer(self):
        for topic,number in [('supplier interviews',13),('change requests',71)]:
            question=f'According to the case study "A Synthetic Decision", how many {topic} were recorded? Cite the exact page.'
            blurb=hit('An introduction to '+topic,1,source='blurb',locator='unused')
            blurb.update(locator_kind='field',section_path='description')
            answer=hit(f'The team recorded {number} {topic}.',7,rank=.9)
            ranked=select_passages([blurb,answer],question)
            self.assertIs(ranked[0],answer)
            self.assertIn('Synthetic Decision',question_focus(question))
            self.assertIn(topic,question_focus(question))
            self.assertIsNone(evidence_gap(question,[answer]))

    def test_single_letter_definition_beats_an_adjacent_label(self):
        from .search import lexical_query
        for symbol,meaning in [('F','forecast effort'),('X','eligible duration')]:
            question=f'What does the letter {symbol} stand for?'
            label=hit(f'Certificate checked: configuration {symbol}.',2)
            definition=hit(f'{symbol} = {meaning}.',7,rank=.9)
            self.assertIn(symbol.casefold(),lexical_query(question).split(' OR '))
            self.assertEqual(select_passages([label,definition],question)[0],definition)
            self.assertEqual(evidence_gap(question,[label]),'identifier_definition_not_found')
            self.assertIsNone(evidence_gap(question,[definition]))

    def test_complementary_pages_beat_unrelated_component_diversity(self):
        invited=hit('The consultation invited 31 households.',4,rank=1)
        response=hit('There were 19 unique consultation respondents.',5,rank=.96)
        other=hit('The project established governance meetings.',8,'other',rank=.9)
        selected=select_passages([invited,other,response],
            'How many households were invited and how many unique consultation respondents participated?',limit=2)
        # The exact "unique consultation respondents" relationship ranks first;
        # both requested facts still displace unrelated component diversity.
        self.assertEqual(selected,[response,invited])
        self.assertEqual([r['page_start'] for r in selected],[5,4])

    def test_same_page_numbers_different_files_and_duplicate_text(self):
        one=hit('The sponsor approves the change.',5,source='one')
        duplicate=hit(one['text'],6,source='duplicate',rank=.99)
        two=hit('The supplier documents the change cost.',5,source='two',rank=.98)
        selected=select_passages([one,duplicate,two],'Who approves the change and documents its cost?')
        self.assertEqual({r['canonical_key'] for r in selected},{'one','two'})
        self.assertTrue(all(r['page_start']==5 for r in selected))

    def test_uncovered_clause_targets_original_question_only(self):
        q='What causes supplier delay, and how does contingency funding resolve the delivery exposure?'
        first=[hit('Supplier delay follows late drawings.')]
        self.assertEqual(evidence_gap(q,first),'uncovered_question_terms')
        self.assertIn('contingency funding',refinement_query(q,first))
        self.assertNotIn('late drawings',refinement_query(q,first))

    def test_source_name_cannot_hide_missing_answer_terms_and_refinement_keeps_it(self):
        q='In the Harbourfield New Bridge Procurement Review case, what calibration certificate identifier covers the violet prototype crane?'
        rows=[hit('Harbourfield New Bridge Procurement Review. The case concerns procurement planning.')]
        self.assertEqual(evidence_gap(q,rows),'uncovered_question_terms')
        self.assertIn('Harbourfield',refinement_query(q,rows))
        self.assertIn('calibration certificate',refinement_query(q,rows))

    def test_authored_case_title_punctuation_and_ambiguity(self):
        rows={'case':{'title':'Reading · Week-17 - Case study - The Delayed Drawing'},
            'other':{'title':'A different resource'}}
        self.assertEqual(list(named_case_activities('What does "The Delayed Drawing" case establish?',rows)),['case'])
        self.assertIs(named_case_activities('Compare The Delayed Drawing case with the other reading.',rows),rows)
        ambiguous={**rows,'duplicate':rows['case']}
        self.assertEqual(set(named_case_activities('What does The Delayed Drawing case establish?',ambiguous)),{'case','duplicate'})

    def test_unique_authored_case_name_with_format_suffix_and_ambiguous_names(self):
        rows={'case':{'title':'Harbourfield Procurement Decisions - case reading'},
            'lesson':{'title':'Procurement decision principles'}}
        for question in ('In the Harbourfield case, why was approval deferred?',
                         'According to the Harbourfield reading, what was approved?'):
            self.assertEqual(list(named_case_activities(question,rows)),['case'])
        ambiguous={**rows,'second':{'title':'Harbourfield Delivery Review - case reading'}}
        self.assertEqual(set(named_case_activities('In the Harbourfield case, what changed?',ambiguous)),{'case','second'})
        self.assertIs(named_case_activities('Compare the Harbourfield case with the reading.',rows),rows)
        self.assertIs(named_case_activities('In the case reading, why was approval deferred?',rows),rows)


@override_settings(STUDIO_KNOWLEDGE_MODE='hybrid',STUDIO_KNOWLEDGE_NAMESPACE='synthetic',STUDIO_KNOWLEDGE_QUERY_PROFILE='')
class RefinementTests(SimpleTestCase):
    def test_failed_optional_retry_retains_verified_first_pass_and_reports_failure(self):
        tools=toolset();store=Mock();files=Mock();files.stamp.return_value='current'
        store.rows.return_value=[dict(id='file',component_id='reading',resolver_kind='curriculum_upload',
            canonical_key='file',field_locator='file',storage_stamp='current',extraction_coverage={'text':1})]
        retriever=HybridRetriever(tools,store,files)
        initial=hit('The consultation invited 31 households.',4)
        with patch('learner_api.canonical_learning.require_profile',return_value={'id':7,'learner_type':'commercial'}), \
             patch('learner_api.canonical_learning.query',return_value=[{'enrolment_id':7,'learner_type':'commercial'}]), \
             patch('learner_api.studio_scope.assigned_component_ids',return_value=['reading']), \
             patch('learner_api.studio_ai.knowledge.integration.retrieve',side_effect=[([initial],[]),RuntimeError('synthetic retry failure')]):
            result=retriever.search('What supplier certification identifier confirms prototype inspection approval?',component_id='reading')
        self.assertEqual(result['sources'][0]['excerpt'],initial['text'])
        self.assertEqual(result['sources'][0]['reference'],'PDF page 4')
        self.assertIn('targeted_retrieval_unavailable',result['limitations'])
        self.assertEqual(result['evidenceCheck']['refinement']['status'],'unavailable')

    def test_second_retrieval_keeps_owner_scope_pages_and_fresh_file_checks(self):
        for kind in ('commercial','apprenticeship'):
            with self.subTest(kind=kind):
                tools=toolset(kind);tools.context['_teachingOnly']=True
                store=Mock();files=Mock();files.stamp.return_value='current'
                store.rows.return_value=[dict(id='file',component_id='reading',resolver_kind='curriculum_upload',
                    canonical_key='file',field_locator='file',storage_stamp='current',extraction_coverage={'text':1})]
                retriever=HybridRetriever(tools,store,files)
                initial=hit('Introduction to consultation.',1)
                answer=hit('The consultation invited 31 households and received 19 unique responses.',7)
                with patch('learner_api.canonical_learning.require_profile',return_value={'id':7,'learner_type':kind}), \
                     patch('learner_api.canonical_learning.query',return_value=[{'enrolment_id':7,'learner_type':kind}]), \
                     patch('learner_api.studio_scope.assigned_component_ids',return_value=['reading']), \
                     patch('learner_api.studio_ai.knowledge.integration.retrieve',side_effect=[([initial],[]),([answer],[])]) as retrieve:
                    result=retriever.search('How many households were invited and how many unique responses were received?',component_id='reading')
                self.assertEqual(retrieve.call_count,2)
                first,second=retrieve.call_args_list
                self.assertEqual(first.args[1:3],second.args[1:3])
                self.assertTrue(second.kwargs['body_only'])
                self.assertEqual(result['sources'][0]['reference'],'PDF page 7')
                self.assertEqual(result['sources'][0]['componentId'],'reading')
                self.assertEqual(result['sources'][0]['weekId'],tools.context['weekId'])
                self.assertEqual(retriever.refinements,1)
                files.stamp.assert_called();files.read.assert_not_called()

    def test_empty_unauthorized_scope_never_refines_or_exposes_another_source(self):
        tools=toolset();retriever=HybridRetriever(tools,Mock(),Mock())
        with patch('learner_api.canonical_learning.require_profile',return_value={'id':7,'learner_type':'commercial'}), \
             patch('learner_api.studio_ai.knowledge.integration.retrieve') as retrieve:
            result=retriever.search('Explain the private case.',component_id='foreign')
        self.assertEqual(result['retrieval']['status'],'invalid_scope')
        retrieve.assert_not_called()
