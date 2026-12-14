"""Synthetic inputs only: extraction, prompt transport and complete output.

These tests do not claim to evaluate a live model's interpretation of consent.
"""
from copy import deepcopy
from contextlib import nullcontext
from inspect import unwrap
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import JsonResponse

from .meeting_summary_context import build_review_context, context_fingerprint, previous_targets, request_answers
from .views import MeetingSummaryContext, meeting_summary_plain_text, normalize_meeting_summary_payload, openai_meeting_summary
from . import views


def field(key, answer=None, **extra):
    return {'id': key, 'title': key, 'fieldType': 'text_multiline', 'answer': answer, **extra}


class ReviewContextTests(SimpleTestCase):
    def test_previous_targets_prioritize_outstanding_cap_at_three_and_keep_recorded_outcomes(self):
        for key in ('mcmPlanning', 'reviewPlanning'):
            definition = {key: {'previousTargets': [
                {'id': 'done', 'focus': 'Completed target'},
                {'id': 'partial', 'focus': 'Partly completed target'},
                {'id': 'open', 'focus': 'Open target'},
                {'id': 'unknown', 'focus': 'Unreviewed target'},
                {'id': 'fourth', 'focus': 'Fourth outstanding target'},
            ], 'previousOutcomes': {'done': 'achieved', 'partial': 'partial', 'open': 'not-achieved'}}}
            before = deepcopy(definition)
            result = build_review_context(definition)['previousTargets']
            self.assertEqual([row['outcome'] for row in result], ['Partly achieved', 'Not achieved', 'Not reviewed'])
            self.assertEqual([row['focus'] for row in result], ['Partly completed target', 'Open target', 'Unreviewed target'])
            self.assertTrue(all(row['outstanding'] for row in result))
            self.assertEqual(definition, before)

    def test_imported_calendar_context_queries_only_the_owned_profile_and_event(self):
        from .meeting_summary_context import context_for_calendar_record
        record = SimpleNamespace(event_key='imported-review:synthetic', learner_profile_id=42,
                                 owner_email='coach@example.invalid')
        with patch('coach_api.models.ImportedReviewInstance.objects.filter') as query:
            query.return_value.first.return_value = None
            self.assertEqual(context_for_calendar_record(record)['questions'], [])
            query.assert_called_once_with(event_key=record.event_key, learner_profile_id=42,
                                          owner_email__iexact=record.owner_email)
    def test_previous_imported_mcm_target_keeps_its_calendar_month_in_summary_context(self):
        definition = {'reviewPlanning': {'previousTargets': [
            {'id': 'target-1', 'focus': 'Complete module', 'evidence': 'Portfolio entry',
             'dueAt': '', 'dueMonth': '2026-12'},
        ], 'previousOutcomes': {}}}
        self.assertEqual(previous_targets(definition)[0]['dueMonth'], '2026-12')
        self.assertEqual(previous_targets(definition)[0]['dueAt'], '')

    def test_current_answers_override_saved_without_writing_or_attributing_them_to_learner(self):
        definition = {'sections': [{'fields': [field('Progress', 'Old answer'), field('Clear', 'Old')]}]}
        before = deepcopy(definition)
        result = build_review_context(definition, {'Progress': 'Current draft', 'Clear': None, 'other-review-field': 'Secret'})
        self.assertEqual(definition, before)
        self.assertEqual([row['answer'] for row in result['questions']], ['Current draft', None])
        self.assertTrue(all(row['answerSource'] == 'Coach draft' and row['answerAuthor'] == 'Not verified' for row in result['questions']))
        self.assertNotIn('Secret', json.dumps(result))

    def test_empty_form_and_unanswered_questions_are_available_without_fabricated_answers(self):
        self.assertEqual(build_review_context()['questions'], [])
        result = build_review_context({'sections': [{'fields': [field('Progress')]}]})
        self.assertEqual(result['questions'][0]['question'], 'Progress')
        self.assertIsNone(result['questions'][0]['answer'])

    def test_question_guidance_is_included_without_html_or_author_metadata(self):
        result = build_review_context({'sections': [{'fields': [field('Progress', configuration={
            'description': '<p>Which work example demonstrates this skill?</p>', 'respondentRoles': ['participant'],
        }, answeredBy='private@example.invalid')]}]})
        self.assertEqual(result['questions'][0]['questionDetail'], 'Which work example demonstrates this skill?')
        self.assertNotIn('private@example.invalid', json.dumps(result))

    def test_summary_signatures_files_and_hidden_branches_are_not_model_input(self):
        definition = {'sections': [{'fields': [
            field('Summary', 'Prior AI output', configuration={'semanticKey': 'meeting_summary'}),
            field('Signature', 'data:image/private', fieldType='signature'),
            field('File', 'https://private.invalid/token', fieldType='file'),
            field('Hidden', 'Private', visible=False),
            field('Branch', 'no', fieldType='boolean_case_block',
                  yesFields=[field('Stale hidden answer', 'Secret')], noFields=[field('Visible question', 'Answer')]),
        ]}, {'enabled': False, 'fields': [field('Disabled', 'Secret')]}]}
        result = build_review_context(definition)
        self.assertEqual([row['question'] for row in result['questions']], ['Branch', 'Visible question'])

    def test_context_limits_are_explicit_and_complete_rows_remain_valid(self):
        result = build_review_context({'sections': [{'fields': [field(str(i), 'x' * 5000) for i in range(80)]}]})
        self.assertTrue(result['truncated'])
        self.assertTrue(result['questions'][0]['answerTruncated'])
        self.assertLess(len(result['questions']), 80)
        self.assertNotEqual(context_fingerprint(result), context_fingerprint(build_review_context()))

    def test_json_and_upload_context_accept_clear_values_but_reject_wrong_shapes(self):
        factory = RequestFactory()
        for request in (factory.post('/', {'reviewAnswers': {'q': None}}, content_type='application/json'),
                        factory.post('/', {'reviewAnswers': json.dumps({'q': None})})):
            self.assertEqual(request_answers(request), {'q': None})
        for value in (None, [], 'invalid'):
            with self.assertRaises(ValueError):
                request_answers(factory.post('/'), {'reviewAnswers': value})

    def test_calendar_context_cannot_load_another_learners_questions(self):
        from .meeting_summary_context import context_for_calendar_record
        record = SimpleNamespace(review_instance_id='synthetic', learner_profile_id=1, owner_email='coach@example.invalid', pk=7)
        with patch('curriculum_api.review_management.infrastructure.instance_rows.get_review_instance', return_value={
                'learner_id': 2, 'coach_email': record.owner_email, 'calendar_event_id': 7}), \
                patch('curriculum_api.review_management.application.instance_definitions.review_instance_form_definition') as definition:
            self.assertEqual(context_for_calendar_record(record)['questions'], [])
            definition.assert_not_called()


class NativeSummaryContextTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch('socket.socket', side_effect=AssertionError('Live network forbidden')))
        self.row = {'id': 'synthetic', 'status': 'in-progress', 'learner_id': 1}
        self.definition = {'template': {'reviewTypeCode': 'mcm'}, 'sections': [{'fields': [
            field('question', 'Saved'), field('summary', configuration={'semanticKey': 'meeting_summary'}),
        ]}]}
        self.authorize = self.enterContext(patch.object(views, '_authorized_review_instance', return_value=(self.row, None)))
        self.enterContext(patch.object(views.review_application_instance_definitions, 'review_instance_form_definition', return_value=self.definition))
        self.enterContext(patch.object(views.review_domain_instance_definitions, 'meeting_summary_field', return_value={'id': 'summary'}))
        self.calendar = self.enterContext(patch.object(views, '_review_instance_calendar_record', return_value=None))
        self.enterContext(patch.object(views, '_review_instance_meeting_summary_context', return_value=MeetingSummaryContext(event_type='mcr')))
        self.ai = self.enterContext(patch.object(views, 'openai_meeting_summary', return_value=({'overview': 'Synthetic summary'}, 'fake')))

    def upload(self, answers=None):
        data = {'transcript': SimpleUploadedFile('synthetic.vtt', b'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v Learner>My example.</v>', content_type='text/vtt')}
        if answers is not None:
            data['reviewAnswers'] = json.dumps(answers)
        return unwrap(views.coach_review_instance_meeting_summary)(RequestFactory().post('/', data), 'synthetic')

    def test_upload_uses_current_answers_with_no_booking_and_no_other_answers_written(self):
        response = self.upload({'question': 'Current answer'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.ai.call_args.kwargs['review_context']['questions'][0]['answer'], 'Current answer')
        self.assertEqual(self.definition['sections'][0]['fields'][0]['answer'], 'Saved')

    def test_upload_works_with_no_questions_and_submitted_forms_cannot_generate(self):
        self.definition['sections'] = []
        self.assertEqual(self.upload().status_code, 200)
        self.assertEqual(self.ai.call_args.kwargs['review_context']['questions'], [])
        self.ai.reset_mock()
        for status in ('awaiting-signature', 'completed'):
            self.row['status'] = status
            self.assertEqual(self.upload().status_code, 409)
        self.ai.assert_not_called()

    def test_unauthorised_review_does_not_read_questions_or_call_ai(self):
        self.authorize.return_value = (None, JsonResponse({'detail': 'Not found'}, status=404))
        self.assertEqual(self.upload().status_code, 404)
        self.ai.assert_not_called()

    def test_changed_context_regenerates_from_saved_transcript_without_a_graph_call(self):
        record = SimpleNamespace(event_type='mcr')
        self.calendar.return_value = record
        with patch.object(views, 'stored_coach_meeting_summary', return_value={'status': 'ready', 'contextFingerprint': 'old'}), \
                patch.object(views, 'stored_coach_meeting_transcript_for_summary', return_value={'text': 'Learner: Example'}), \
                patch.object(views, 'fetch_coach_meeting_graph_snapshot') as graph, \
                patch.object(views, 'ensure_coach_meeting_summary', return_value={'status': 'ready'}) as generate, \
                patch.object(views, '_review_instance_meeting_summary_source', return_value={'summaryText': 'New summary'}):
            request = RequestFactory().post('/', {'reviewAnswers': {'question': 'Changed'}}, content_type='application/json')
            self.assertEqual(unwrap(views.coach_review_instance_meeting_summary)(request, 'synthetic').status_code, 200)
            graph.assert_not_called()
            self.assertEqual(generate.call_args.kwargs['review_context']['questions'][0]['answer'], 'Changed')

    def test_edited_summary_is_preserved_even_when_context_changes(self):
        self.calendar.return_value = SimpleNamespace(event_type='mcr')
        with patch.object(views, 'stored_coach_meeting_summary', return_value={'status': 'edited', 'contextFingerprint': 'old'}), \
                patch.object(views, 'fetch_coach_meeting_graph_snapshot') as graph, \
                patch.object(views, 'ensure_coach_meeting_summary') as generate, \
                patch.object(views, '_review_instance_meeting_summary_source', return_value={'summaryText': 'Coach edit'}):
            request = RequestFactory().post('/', {'reviewAnswers': {'question': 'Changed'}}, content_type='application/json')
            response = unwrap(views.coach_review_instance_meeting_summary)(request, 'synthetic')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(json.loads(response.content)['meetingSummarySource']['summaryText'], 'Coach edit')
            graph.assert_not_called()
            generate.assert_not_called()

    def test_malformed_draft_is_rejected_before_any_provider_call(self):
        request = RequestFactory().post('/', {'reviewAnswers': []}, content_type='application/json')
        response = unwrap(views.coach_review_instance_meeting_summary)(request, 'synthetic')
        self.assertEqual(response.status_code, 400)
        self.ai.assert_not_called()


class ImportedUploadContextTests(SimpleTestCase):
    def test_both_review_families_forward_current_answers_to_upload_generation_without_saving_them(self):
        from . import migrated_summary_upload as upload
        self.enterContext(patch('socket.socket', side_effect=AssertionError('Live network forbidden')))
        owner = 'coach@example.invalid'
        overlay = SimpleNamespace(pk=1, owner_email=owner, event_key='imported-review:synthetic',
            learner_id=2, source_review_id=3, status='in-progress', answers={'question': 'Saved'}, template_snapshot={})
        for family in ('aptem_mcm', 'aptem_progress_review'):
            with self.subTest(family=family):
                definition = {'template': {'reviewTypeCode': family}, 'sections': [{'fields': [field('question', 'Saved')]}]}
                with patch.object(upload, '_coach_review', return_value=(owner, definition)), \
                        patch.object(views, '_owned_migrated_overlay', return_value=overlay), \
                        patch.object(upload, '_binding_error', return_value=None), \
                        patch.object(upload.transaction, 'atomic', side_effect=nullcontext), \
                        patch.object(upload, 'claim', return_value='synthetic-lease'), \
                        patch.object(upload, 'release'), \
                        patch.object(upload, '_generate_upload', return_value=JsonResponse({})) as generate:
                    request = RequestFactory().post('/', {
                        'transcript': SimpleUploadedFile('synthetic.txt', b'Learner: My example.', content_type='text/plain'),
                        'reviewAnswers': json.dumps({'question': 'Current draft'}),
                    })
                    response = unwrap(upload.migrated_review_summary_upload)(request, overlay.event_key)
                    self.assertEqual(response.status_code, 200)
                    context = generate.call_args.args[4]
                    self.assertEqual(context.review_context['questions'][0]['answer'], 'Current draft')
                    self.assertEqual(overlay.answers, {'question': 'Saved'})


@override_settings(OPENAI_API_KEY='synthetic-key')
class TranscriptLedSummaryTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch('socket.socket', side_effect=AssertionError('Live network forbidden')))
        self.enterContext(patch('coach_api.views.resolve_review_display_title', return_value='Monthly Coaching Meeting'))
        self.client = self.enterContext(patch('openai.OpenAI')).return_value
        self.payload = {'title': 'Review', 'overview': 'A selective review of evidence.',
            'strengths': [], 'developmentAreas': [], 'previousTargets': [], 'agreedTargets': [],
            'actions': [], 'support': []}
        self.context = MeetingSummaryContext(event_type='mcr')

    def generate(self, transcript='Coach: Let us review progress.', form=None):
        self.client.chat.completions.create.return_value = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps(self.payload)))])
        return openai_meeting_summary(self.context, transcript, review_context=form)[0]

    def test_transcript_is_required_even_with_completed_form(self):
        with self.assertRaises(ValueError):
            self.generate('  ', build_review_context({'sections': [{'fields': [field('q', 'Written answer')]}]}))
        self.client.chat.completions.create.assert_not_called()

    def test_optional_question_context_and_source_labels_reach_provider(self):
        form = build_review_context({'sections': [{'fields': [field('How did you progress?', 'Written only')]}]})
        self.generate(form=form)
        messages = self.client.chat.completions.create.call_args.kwargs['messages']
        self.assertIn('How did you progress?', messages[1]['content'])
        self.assertIn('Written only', messages[1]['content'])
        self.assertIn('supporting context', messages[0]['content'])
        self.assertIn('not proof of agreement', messages[0]['content'])
        self.assertTrue(messages[1]['content'].endswith('Transcript:\nCoach: Let us review progress.'))
        self.generate(form=build_review_context())
        self.assertIn('No form questions available', self.client.chat.completions.create.call_args.kwargs['messages'][1]['content'])

    def test_a_stored_richer_summary_keeps_its_long_feedback_when_read_back(self):
        """The earlier schema is still rendered as it was saved, uncapped."""
        feedback = 'Question/topic: Portfolio | Learner response: ' + ('Explains a relevant work example. ' * 7) + '| Coach feedback: Check the evidence against the criteria.'
        stored = {'title': 'Review', 'overview': 'Saved overview', 'keyPoints': [feedback],
                  'strengths': ['Transcript: Coach confirms clear explanation.'],
                  'developmentAreas': ['Transcript: Evidence needs checking.'],
                  'agreedTargets': [], 'actions': [], 'notAgreed': [], 'nextSteps': [], 'support': []}
        summary = normalize_meeting_summary_payload(stored)
        self.assertEqual(summary['keyPoints'], [feedback])
        rendered = meeting_summary_plain_text(summary)
        self.assertIn('Coach feedback: Check the evidence against the criteria.', rendered)
        self.assertIn('Strengths\n', rendered)
        self.assertIn('Areas for development\n', rendered)

    def test_rejected_actions_are_removed_from_plan_and_unknown_status_is_not_agreed(self):
        stored = {'title': 'Review', 'overview': 'Saved overview', 'keyPoints': [], 'strengths': [],
                  'developmentAreas': [], 'agreedTargets': [], 'notAgreed': [], 'nextSteps': [], 'support': [],
                  'actions': [
                      {'title': 'Declined step', 'status': 'Rejected'},
                      {'title': 'Withdrawn step', 'status': 'Withdrawn'},
                      {'title': 'Pending proposal', 'status': 'unknown'},
                  ]}
        summary = normalize_meeting_summary_payload(stored)
        self.assertEqual([item['title'] for item in summary['actions']], ['Pending proposal'])
        self.assertEqual(summary['actions'][0]['status'], 'Proposed')
        self.assertEqual(summary['actions'][0]['owner'], 'Not agreed')
        self.assertEqual(summary['notAgreed'], ['Rejected: Declined step', 'Withdrawn: Withdrawn step'])

    def test_prompt_requires_both_parties_and_separates_a_booking_from_a_deadline(self):
        self.generate('Coach: Upload by Friday.\nLearner: No, I cannot agree to that.')
        prompt = self.client.chat.completions.create.call_args.kwargs['messages'][1]['content']
        for instruction in ('accepted by both the learner and coach in the transcript',
                            'word the task as a proposal, not a commitment',
                            'never default an unknown owner to Learner',
                            'next-meeting date is not an action deadline'):
            self.assertIn(instruction, prompt)
