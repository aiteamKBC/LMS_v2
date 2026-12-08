"""Summary transport/answer compatibility with synthetic AI responses only.

These tests verify prompt input, the brief schema's mechanical length caps and
preservation of the output through normalisation and form binding. They do not
evaluate a live model's accuracy: whether a bullet is actually useful rather
than generic is a judgement only a real transcript can show.
"""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from .migrated_summary_generation import apply_suggestion
from .views import (
    BRIEF_SUMMARY_ACTION_TITLE,
    BRIEF_SUMMARY_ACTIONS,
    BRIEF_SUMMARY_LIMITS,
    COACH_MEETING_SUMMARY_TRANSCRIPT_CHARS,
    MeetingSummaryContext,
    meeting_summary_plain_text,
    normalize_meeting_summary_action,
    openai_meeting_summary,
)


TRANSCRIPT = (
    'Coach: Last month we agreed you would compare the two KSB examples. How did that go?\n'
    'Learner: I did not get to it, work was busy.\n'
    'Coach: Can we agree the target is to demonstrate both KSBs through two reflected examples by Friday?\n'
    'Learner: Yes, I agree.\n'
    'Coach: Please upload the examples to your portfolio by Friday, and do the comparison this time.\n'
    'Learner: I will.\n'
    'Coach: You could define a baseline before you measure the improvement.\n'
    'Learner: I will think about it.\n'
)
PREVIOUS = [{
    'focus': 'Compare the two KSB examples', 'evidence': 'Portfolio note',
    'dueAt': '2026-11-20T17:00:00Z', 'outcome': 'Not achieved', 'outstanding': True,
}]
CONTEXT = {'questions': [], 'truncated': False,
           'availability': 'No form questions available', 'previousTargets': PREVIOUS}
EXPECTED = {
    'title': 'Progress Review',
    'overview': 'Reviewed portfolio evidence and agreed one target for next month.',
    'strengths': ['Links work examples to KSBs (coach-confirmed).'],
    'developmentAreas': ['Reflections stay descriptive rather than analytical.'],
    'previousTargets': ['Not done: compare the two KSB examples; work was busy.'],
    'actions': [
        {'title': 'Compare the two KSB examples and note what improved',
         'owner': 'Learner', 'dueDate': 'Friday', 'status': 'Agreed', 'carriedOver': True},
        {'title': 'Upload both examples to the portfolio',
         'owner': 'Learner', 'dueDate': 'Friday', 'status': 'Agreed', 'carriedOver': False},
        {'title': 'Consider defining a baseline before measuring improvement',
         'owner': 'Not agreed', 'dueDate': 'Not agreed', 'status': 'Proposed', 'carriedOver': False},
    ],
    'agreedTargets': ['Demonstrate two KSBs through two reflected work examples by Friday.'],
    'support': [],
}


@override_settings(OPENAI_API_KEY='synthetic-test-key')
class MeetingSummaryPromptTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch('socket.socket', side_effect=AssertionError('Live network forbidden')))
        self.enterContext(patch('coach_api.views.resolve_review_display_title', return_value='Progress Review'))
        self.client = self.enterContext(patch('openai.OpenAI')).return_value
        self.completion = self.client.chat.completions.create
        self.respond(EXPECTED)
        self.context = MeetingSummaryContext(
            event_type='progress-review', learner_name='Synthetic Learner', owner_name='Synthetic Coach',
        )

    def respond(self, payload):
        self.completion.return_value = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload))),
        ])

    def generate(self, transcript=TRANSCRIPT, context=CONTEXT):
        return openai_meeting_summary(self.context, transcript, review_context=context)[0]

    def test_brief_summary_reaches_the_form_answer_with_its_carried_over_step(self):
        summary = self.generate()
        self.assertEqual(summary, EXPECTED)
        rendered = meeting_summary_plain_text(summary)
        # The whole point of this schema: short enough that a coach and learner
        # read it in the meeting rather than scrolling past it.
        self.assertLess(len(rendered), 900)
        for heading in ('\nStrengths\n', '\nAreas for development\n', '\nFrom last time\n',
                        '\nAction plan\n', '\nAgreed targets\n'):
            self.assertIn(heading, rendered)
        self.assertNotIn('Support', rendered)
        self.assertIn('• Links work examples to KSBs (coach-confirmed).', rendered)
        # An unsettled owner or deadline reads as the open question it is,
        # never as the bare marker the model returns.
        self.assertIn('1. Compare the two KSB examples and note what improved '
                      '— Learner, by Friday (agreed, carried over)', rendered)
        self.assertIn('3. Consider defining a baseline before measuring improvement '
                      '— owner to be agreed, deadline to be agreed (proposed)', rendered)
        self.assertNotIn('Not agreed', rendered)
        self.assertNotIn('2. Upload both examples to the portfolio — Learner, by Friday (agreed, carried over)',
                         rendered)

        overlay = SimpleNamespace(
            owner_email='coach@example.invalid', status='in-progress', answers={}, meeting_intelligence={},
            template_snapshot={'templateSource': {'family': 'PR'}, 'sections': [{
                'key': 'review', 'fields': [{'key': 'summary', 'title': 'Meeting Summary',
                    'aptemType': 13, 'semanticKey': 'meeting_summary'}],
            }]},
        )
        binding = apply_suggestion(overlay, {}, summary, {'source': 'uploaded_transcript'})
        self.assertEqual(binding['status'], 'populated')
        self.assertEqual(overlay.answers['summary'], rendered)

    def test_an_overlong_response_is_cut_to_the_caps_rather_than_trusted(self):
        """Brevity is enforced here, not asked for in the prompt and hoped for."""
        payload = deepcopy(EXPECTED)
        payload['title'] = 'T' * 400
        payload['overview'] = 'O' * 900
        for key in BRIEF_SUMMARY_LIMITS:
            payload[key] = [f'{key} {index} ' + 'x' * 900 for index in range(8)]
        payload['actions'] = [{'title': f'Action {index} ' + 'y' * 400, 'owner': 'Z' * 200,
                               'dueDate': 'D' * 200, 'status': 'Agreed', 'carriedOver': True}
                              for index in range(8)]
        self.respond(payload)
        summary = self.generate()
        self.assertLessEqual(len(summary['title']), 100 + 2)
        self.assertLessEqual(len(summary['overview']), 220 + 2)
        for key, (limit, item_limit) in BRIEF_SUMMARY_LIMITS.items():
            self.assertLessEqual(len(summary[key]), limit)
            for item in summary[key]:
                self.assertLessEqual(len(item), item_limit + 2)
        self.assertLessEqual(len(summary['actions']), BRIEF_SUMMARY_ACTIONS)
        for action in summary['actions']:
            self.assertLessEqual(len(action['title']), BRIEF_SUMMARY_ACTION_TITLE + 2)
            self.assertLessEqual(len(action['owner']), 60 + 2)
            self.assertLessEqual(len(action['dueDate']), 40 + 2)

    def test_a_summary_that_drops_an_outstanding_previous_target_is_rejected(self):
        payload = deepcopy(EXPECTED)
        payload['previousTargets'] = []
        self.respond(payload)
        with self.assertRaises(RuntimeError):
            self.generate()

    def test_an_achieved_previous_target_does_not_force_a_report(self):
        payload = deepcopy(EXPECTED)
        payload['previousTargets'] = []
        self.respond(payload)
        achieved = [{**PREVIOUS[0], 'outcome': 'Achieved', 'outstanding': False}]
        summary = self.generate(context={**CONTEXT, 'previousTargets': achieved})
        self.assertEqual(summary['previousTargets'], [])

    def test_previous_targets_reach_the_prompt_as_an_authoritative_block(self):
        self.generate()
        options = self.completion.call_args.kwargs
        self.assertEqual(options['response_format'], {'type': 'json_object'})
        self.assertEqual([message['role'] for message in options['messages']], ['system', 'user'])
        system, prompt = (message['content'] for message in options['messages'])
        self.assertIn(json.dumps(PREVIOUS, ensure_ascii=False), prompt)
        self.assertIn('meeting cannot change it', prompt)
        self.assertIn('must appear here as a step that covers it, with carriedOver set to true', prompt)
        # The previous targets are presented once, under their own heading, so
        # the form-context blob cannot be read as the authority on an outcome.
        self.assertNotIn('previousTargets', prompt.split('Optional review form context')[1])
        self.assertIn('booking meetings are actions, never', system)
        self.assertIn('Generic filler is worse than', system)
        self.assertIn('Learner: Synthetic Learner', prompt)
        self.assertIn('Coach: Synthetic Coach', prompt)
        self.assertTrue(prompt.endswith('Transcript:\n' + TRANSCRIPT))

    def test_unknown_owner_and_relative_deadline_are_not_replaced_by_defaults(self):
        summary = self.generate()
        self.assertEqual(summary['actions'][0]['dueDate'], 'Friday')
        self.assertEqual(summary['actions'][2]['owner'], 'Not agreed')
        self.assertEqual(summary['actions'][2]['dueDate'], 'Not agreed')
        self.assertEqual(normalize_meeting_summary_action({'title': 'Consider a comparison'})['owner'], 'Not agreed')

    def test_a_step_is_only_carried_over_when_the_response_says_so(self):
        payload = deepcopy(EXPECTED)
        payload['actions'] = [{**EXPECTED['actions'][0], 'carriedOver': 'yes'}]
        self.respond(payload)
        summary = self.generate()
        self.assertIs(summary['actions'][0]['carriedOver'], False)
        self.assertNotIn('carried over', meeting_summary_plain_text(summary))

    def test_empty_lists_stay_empty_when_nothing_was_agreed(self):
        payload = deepcopy(EXPECTED)
        payload.update(actions=[], agreedTargets=[], strengths=[])
        self.respond(payload)
        summary = self.generate()
        self.assertEqual(summary['actions'], [])
        self.assertEqual(summary['agreedTargets'], [])
        rendered = meeting_summary_plain_text(summary)
        self.assertIn('Agreed targets\nNo agreed target found in the available transcript.', rendered)
        self.assertNotIn('commitments agreed', rendered)
        self.assertNotIn('Strengths', rendered)

    def test_summaries_stored_under_the_earlier_schemas_keep_their_own_sections(self):
        richer = {**deepcopy(EXPECTED), 'keyPoints': ['Question/topic: Evidence | Learner response: ...'],
                  'nextSteps': ['Quality check: verify the uploads.'], 'notAgreed': []}
        del richer['previousTargets']
        text = meeting_summary_plain_text(richer)
        self.assertIn('Key points\n', text)
        self.assertIn('Next steps\n', text)
        self.assertNotIn('From last time', text)

        legacy = {'title': 'Historical recap', 'overview': 'Saved overview',
                  'keyPoints': ['A point'], 'actions': [], 'nextSteps': [], 'support': []}
        legacy_text = meeting_summary_plain_text(legacy)
        self.assertIn('Key points\n', legacy_text)
        self.assertNotIn('Agreed targets', legacy_text)
        self.assertNotIn('\nAction plan\n', legacy_text)

    def test_transcript_input_limit_is_preserved(self):
        text = 'x' * COACH_MEETING_SUMMARY_TRANSCRIPT_CHARS
        self.generate(transcript=text + 'EXCLUDED_END')
        prompt = self.completion.call_args.kwargs['messages'][1]['content']
        self.assertTrue(prompt.endswith('Transcript:\n' + text))
        self.assertNotIn('EXCLUDED_END', prompt)

    def test_invalid_summary_still_fails_instead_of_becoming_a_successful_answer(self):
        incomplete = deepcopy(EXPECTED)
        del incomplete['strengths']
        for content in ('not JSON', '', json.dumps({'actions': EXPECTED['actions']}),
                        json.dumps(incomplete), json.dumps({**EXPECTED, 'overview': ''})):
            with self.subTest(content=content[:40]):
                self.completion.return_value = SimpleNamespace(choices=[
                    SimpleNamespace(message=SimpleNamespace(content=content)),
                ])
                with self.assertRaises(RuntimeError):
                    self.generate()
