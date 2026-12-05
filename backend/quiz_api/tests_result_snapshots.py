"""Historical rendering regression tests; all data access is doubled."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, RequestFactory
from django.urls import resolve

from quiz_api.result_snapshots import resolve_question_result
from quiz_api.views import _serialize_attempt_for_student
from quiz_api import views
from learner_api import canonical_learning as canonical, monthly_logs


class ResultSnapshotTests(SimpleTestCase):
    def setUp(self):
        self.saved = dict(questionId=1, questionText='Saved question', type='single_choice',
                          possible=0, chosenText='Saved selection', correctText='Saved key',
                          chosenAnswerId=[4], correctAnswerId=[5], correct=False, earned=0,
                          imageUrl='https://example.invalid/saved.png')

    def test_snapshot_fields_and_scores_do_not_follow_live_edits(self):
        original = deepcopy(self.saved)
        before = resolve_question_result(self.saved, {'text':'Old','possible':2}, {4:'Old',5:'Old'})
        after = resolve_question_result(self.saved, {'text':'New','possible':9}, {4:'New',5:'New'})
        self.assertEqual(before, after)
        self.assertEqual(after['possible'], 0)
        self.assertEqual(self.saved, original)

    def test_explicit_empty_answers_and_image_are_not_missing(self):
        saved = {**self.saved, 'chosenText':None, 'correctText':'', 'imageUrl':'', 'questionText':''}
        resolved = resolve_question_result(saved, {'text':'New','imageUrl':'new.png'}, {4:'New',5:'New'})
        self.assertIsNone(resolved['chosenText'])
        for key in ('correctText','imageUrl','questionText'):
            self.assertEqual(resolved[key], '')

    def test_missing_and_incomplete_legacy_fields_fall_back_individually(self):
        resolved = resolve_question_result({'questionText':'Saved', 'chosenAnswerId':[4], 'correctAnswerId':[5]},
                                          {'text':'New','possible':2,'imageUrl':'legacy.png'}, {4:'Choice',5:'Key'})
        self.assertEqual((resolved['questionText'],resolved['chosenText'],resolved['correctText']), ('Saved','Choice','Key'))
        self.assertEqual((resolved['possible'],resolved['imageUrl']), (2,'legacy.png'))

    def test_saved_options_resolve_incomplete_labels_without_current_content(self):
        saved = {'chosenAnswerId':[4], 'correctAnswerId':[5], 'answerOptions':[{'id':4,'text':'Original'}]}
        result = resolve_question_result(saved, {}, {4:'Edited',5:'New key'})
        self.assertEqual(result['chosenText'], 'Original')
        self.assertIsNone(result['correctText'])

    def test_missing_historical_answer_never_renders_a_database_identifier(self):
        result = resolve_question_result(
            {'chosenAnswerId': [4], 'correctAnswerId': [999999]},
            {},
            {4: 'Saved selection'},
        )

        self.assertEqual(result['chosenText'], 'Saved selection')
        self.assertIsNone(result['correctText'])

    def test_partially_missing_multi_answer_key_is_unavailable_as_a_whole(self):
        result = resolve_question_result(
            {'correctAnswerId': [5, 999999]},
            {},
            {5: 'Verified label'},
        )

        self.assertIsNone(result['correctText'])

    def test_staff_serializer_uses_the_same_resolution(self):
        result = _serialize_attempt_for_student({'grade':0,'questions':[self.saved]}, {1:{'text':'New','possible':100}}, {4:'New',5:'New'})
        self.assertEqual(result['questions'][0]['text'], 'Saved question')
        self.assertEqual(result['questions'][0]['possible'], 0)
        self.assertEqual(result['questions'][0]['imageUrl'], self.saved['imageUrl'])

    def test_student_results_route_returns_saved_content(self):
        match = resolve('/quiz_api/quizzes/7/students/')
        self.assertEqual(match.func, views.quiz_students)
        learner = SimpleNamespace(id=19, username='Synthetic', email='', programme='', cohort='', group='',
                                  training_plan_progress=[{'kind':'quiz','quizId':7,'grade':0,'questions':[self.saved]}])
        with patch.object(views.QuizPackage.objects,'get',return_value=SimpleNamespace(id=7)), \
             patch.object(views,'_serialize_quiz',return_value={'id':7}), \
             patch.object(views,'_quiz_question_lookup',return_value=({1:{'text':'Edited','possible':99}}, {4:'Edited',5:'Edited'})), \
             patch.object(views.LearnerProfile.objects,'filter') as profiles:
            profiles.return_value.prefetch_related.return_value = [learner]
            response = match.func(RequestFactory().get('/'), **match.kwargs)
        question = json.loads(response.content)['students'][0]['attempts'][0]['questions'][0]
        self.assertEqual((question['text'],question['chosenAnswer'],question['correctAnswer']),
                         ('Saved question','Saved selection','Saved key'))
        self.assertEqual(question['imageUrl'], self.saved['imageUrl'])

    def projected(self, live='New', *, snapshot=True, missing=False, show=True):
        item = {'id':20,'title':'Quiz','category':'Quiz'}
        record = {'id':20,'passed':False,'achieved_score':0,'total_score':1,'attempt':1}
        snap = {k:v for k,v in self.saved.items() if k in ('questionText','type','possible','chosenText','correctText')}
        answer = {'question_ref':1,'chosen_answer_ref':4,'selected':[4],'correct':[5],
                  'is_correct':False,'earned':0,'position':1,'result_snapshot':snap if snapshot else None,
                  'question_image_url':self.saved['imageUrl'] if snapshot else None}
        question = {'question_id':1,'question_text':live,'question_type':'single_choice','image_url':live+'.png',
                    'answer_options':[{'option_id':4,'option_text':live},{'option_id':5,'option_text':live}]}
        responses = [[{'id':7,'title':'Quiz','show_correct_answer':show}], [] if missing else [question], [answer], []]
        with patch.object(canonical,'query',side_effect=responses):
            return canonical.component_parts(item, {'id':19}, record)

    def test_monthly_log_saved_questions_survive_edits_and_archival(self):
        before = self.projected('Before')
        self.assertEqual(before, self.projected('After'))
        self.assertEqual(before, self.projected(missing=True))
        question = before[0]['quiz']['attempt']['quiz_body']['questions'][0]
        self.assertEqual(question['learner_selected_answers'], ['Saved selection'])
        self.assertEqual(question['correct_answers'], ['Saved key'])
        self.assertEqual(question['imageUrl'], self.saved['imageUrl'])
        self.assertEqual(question['answer_options'], [])

    def test_monthly_log_legacy_fallback_and_key_visibility(self):
        question = self.projected(snapshot=False)[0]['quiz']['attempt']['quiz_body']['questions'][0]
        self.assertEqual(question['question_text'], 'New')
        self.assertEqual(question['learner_selected_answers'], ['New'])
        hidden = self.projected(show=False)[0]['quiz']['attempt']['quiz_body']['questions'][0]
        self.assertEqual(hidden['correct_answers'], [])

    def test_monthly_log_route_and_response_integrate_the_saved_projection(self):
        match = resolve('/learner_api/monthly-logs/19/2026-12/activities/20/')
        self.assertEqual(match.func, monthly_logs.content)
        parts = self.projected()
        with patch.object(monthly_logs,'scope',return_value=({'id':19,'_profile':{'id':19}}, 'learner')), \
             patch.object(canonical,'enabled',return_value=True), \
             patch.object(canonical,'content_row',return_value=({'id':20},{'id':20})), \
             patch.object(canonical,'material_parts',return_value=[]), \
             patch.object(canonical,'component_parts',return_value=parts):
            # Authorization itself is covered by the monthly-log security suite.
            response = monthly_logs.content.__wrapped__(RequestFactory().get('/'), **match.kwargs)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['parts'], parts)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
