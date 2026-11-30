"""Organisation/employer input regressions; no database or model-service calls."""
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import DatabaseError
from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from learner_api.models import CommercialUser, Employer, EnrolmentUser, Organisation

from . import ai_marking


class EmployerContextTests(SimpleTestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.learners = stack.enter_context(patch.object(EnrolmentUser.objects, 'filter'))
        self.commercial = stack.enter_context(patch.object(CommercialUser.objects, 'filter'))
        self.employers = stack.enter_context(patch.object(Employer.objects, 'filter'))
        self.organisations = stack.enter_context(patch.object(Organisation.objects, 'filter'))
        self.learners.return_value.values.return_value.first.return_value = {
            'organization': 'Example Company', 'employer': 'Saved Employer', 'employer_id': 17,
        }
        self.employers.return_value.values.return_value.first.return_value = {
            'first_name': 'Example', 'surname': 'Manager', 'employer_group_ids': [42],
        }
        self.organisations.return_value.filter.return_value = self.organisations.return_value
        self.organisations.return_value.values.return_value.__getitem__.return_value = [
            {'name': 'Example Company', 'website': 'https://company.example.test'},
        ]

    def learner(self, **changes):
        self.learners.return_value.values.return_value.first.return_value.update(changes)

    def employer(self, **changes):
        self.employers.return_value.values.return_value.first.return_value.update(changes)

    def test_reads_only_this_learner_and_linked_records_with_minimal_fields(self):
        result = ai_marking.load_employer_context('apprenticeship', '265')
        self.assertEqual(result, {
            'company_name': 'Example Company', 'employer_name': 'Example Manager',
            'company_website': 'https://company.example.test',
        })
        self.learners.assert_called_once_with(pk=265)
        self.learners.return_value.values.assert_called_once_with('organization', 'employer', 'employer_id')
        self.employers.assert_called_once_with(pk=17)
        self.employers.return_value.values.assert_called_once_with('first_name', 'surname', 'employer_group_ids')
        self.organisations.assert_called_once_with(pk__in=[42])
        self.organisations.return_value.filter.assert_called_once_with(name__iexact='Example Company')
        self.organisations.return_value.values.assert_called_once_with('name', 'website')
        self.organisations.return_value.values.return_value.__getitem__.assert_called_once_with(slice(None, 2))
        self.commercial.assert_not_called()

    def test_commercial_learner_uses_its_own_manager_and_saved_names(self):
        self.commercial.return_value.values.return_value.first.return_value = {
            'organization': 'Commercial Company', 'employer': 'Commercial Employer', 'employer_id': None,
        }
        self.assertEqual(ai_marking.load_employer_context('commercial', 266), {
            'company_name': 'Commercial Company', 'employer_name': 'Commercial Employer',
        })
        self.commercial.assert_called_once_with(pk=266)
        self.learners.assert_not_called()
        self.employers.assert_not_called()
        self.organisations.assert_not_called()

    def test_legacy_saved_names_work_without_linked_employer(self):
        self.learner(employer_id=None)
        self.assertEqual(ai_marking.load_employer_context('apprenticeship', 265), {
            'company_name': 'Example Company', 'employer_name': 'Saved Employer',
        })
        self.employers.assert_not_called()
        self.organisations.assert_not_called()

    def test_deleted_employer_keeps_saved_names(self):
        self.employers.return_value.values.return_value.first.return_value = None
        self.assertEqual(ai_marking.load_employer_context('apprenticeship', 265), {
            'company_name': 'Example Company', 'employer_name': 'Saved Employer',
        })
        self.organisations.assert_not_called()

    def test_single_linked_organisation_supplies_missing_company_name(self):
        self.learner(organization=None)
        self.employer(employer_group_ids=['42', 42, 'invalid', None])
        result = ai_marking.load_employer_context('apprenticeship', 265)
        self.assertEqual(result['company_name'], 'Example Company')
        self.organisations.assert_called_once_with(pk__in=[42])
        self.organisations.return_value.filter.assert_not_called()

    def test_multiple_groups_are_restricted_to_the_learners_saved_organisation(self):
        self.employer(employer_group_ids=[42, 43])
        result = ai_marking.load_employer_context('apprenticeship', 265)
        self.assertEqual(result['company_name'], 'Example Company')
        self.organisations.assert_called_once_with(pk__in=[42, 43])
        self.organisations.return_value.filter.assert_called_once_with(name__iexact='Example Company')

    def test_multiple_groups_without_saved_organisation_are_not_guessed(self):
        self.learner(organization='')
        self.employer(employer_group_ids=[42, 43])
        self.assertEqual(ai_marking.load_employer_context('apprenticeship', 265), {
            'employer_name': 'Example Manager',
        })
        self.organisations.assert_not_called()

    def test_missing_or_ambiguous_name_match_does_not_supply_other_company_details(self):
        for matches in ([], [
            {'name': 'Example Company', 'website': 'https://one.example.test'},
            {'name': 'Example Company', 'website': 'https://two.example.test'},
        ]):
            with self.subTest(matches=len(matches)):
                self.organisations.return_value.values.return_value.__getitem__.return_value = matches
                self.assertEqual(ai_marking.load_employer_context('apprenticeship', 265), {
                    'company_name': 'Example Company', 'employer_name': 'Example Manager',
                })

    def test_missing_record_and_empty_fields_are_not_fabricated(self):
        for record in (None, {'organization': None, 'employer': '', 'employer_id': None}):
            with self.subTest(record=record):
                self.learners.return_value.values.return_value.first.return_value = record
                self.assertEqual(ai_marking.load_employer_context('apprenticeship', 265), {})
        self.employers.assert_not_called()
        self.organisations.assert_not_called()

    def test_unknown_kind_or_missing_identity_does_not_query(self):
        for kind, learner_id in (('staff', 265), ('apprenticeship', None), ('commercial', 'invalid')):
            with self.subTest(kind=kind, learner_id=learner_id):
                self.assertEqual(ai_marking.load_employer_context(kind, learner_id), {})
        self.learners.assert_not_called()
        self.commercial.assert_not_called()

    def test_read_failure_is_reported_instead_of_claiming_context_is_absent(self):
        self.employers.side_effect = DatabaseError('synthetic failure')
        with self.assertRaisesRegex(RuntimeError, 'organisation and employer context could not be loaded'):
            ai_marking.load_employer_context('apprenticeship', 265)


@override_settings(OPENAI_MODEL='synthetic-model', OPENAI_API_KEY='synthetic-key')
class MarkingContextDeliveryTests(SimpleTestCase):
    def setUp(self):
        self.submission = {
            'learner': 'Example Learner', 'learnerKind': 'apprenticeship', 'learnerId': 265,
            'activityTitle': 'Example assignment', 'activityId': 'component-1',
            'activityType': 'assignment', 'programme': 'Example programme',
            'learningReflection': 'I applied the learning to a workplace task.',
        }
        self.context = {'company_name': 'Example Company', 'employer_name': 'Example Manager'}
        stack = self.enterContext(ExitStack())
        self.context_loader = stack.enter_context(patch.object(ai_marking, 'load_employer_context', return_value=self.context))
        self.files = stack.enter_context(patch.object(ai_marking, 'collect_evidence_files', return_value=[{
            'filename': 'example.txt', 'text': 'Synthetic uploaded evidence.',
        }]))
        stack.enter_context(patch.object(ai_marking, 'load_component_ksbs', return_value=('K1 Example knowledge', 1)))
        stack.enter_context(patch.object(ai_marking, 'load_epa_plan', return_value=('Synthetic EPA plan.', 'example.pdf')))
        self.client = MagicMock()
        self.client.chat.completions.create.return_value = SimpleNamespace(choices=[
            SimpleNamespace(message=SimpleNamespace(content='Synthetic feedback.')),
        ])
        stack.enter_context(patch.object(ai_marking, '_openai_client', return_value=self.client))

    def test_authored_prompt_receives_company_and_keeps_other_inputs(self):
        system, user = ai_marking.build_messages(
            self.submission, 'Synthetic evidence.', 'K1 Example knowledge', 'Synthetic EPA plan.',
            employer_context=self.context,
        )
        self.assertIn('company_name: Example Company', system)
        self.assertIn('company_industry: not provided', system)
        self.assertIn('person_linkedin_description: not provided', system)
        self.assertIn('employer_name: Example Manager', user)
        self.assertNotIn('Employer context fields and an approved reference set were not supplied', system)
        self.assertNotIn('{{', system)
        self.assertIn('Student Document Content as text:\nSynthetic evidence.', user)
        self.assertIn('K1 Example knowledge', user)
        self.assertIn('EPA_File (end-point assessment plan):\nSynthetic EPA plan.', user)
        self.context_loader.assert_not_called()  # rendering alone starts no data reads

    def test_missing_context_retains_the_existing_absence_note(self):
        system, user = ai_marking.build_messages(self.submission, 'Evidence.', 'K1')
        self.assertIn('company_name: not provided', system)
        self.assertIn('Employer context fields and an approved reference set were not supplied', system)
        self.assertNotIn("Organisation and employer context (from the learner's LMS record)", user)
        self.context_loader.assert_not_called()

    def test_assignment_generation_delivers_context_with_evidence_for_default_and_custom_prompts(self):
        for prompt in (None, 'Keep this custom marking policy exactly as written.'):
            with self.subTest(prompt=prompt):
                self.context_loader.reset_mock()
                text, meta = ai_marking.generate_marking_feedback(self.submission, prompt=prompt)
                self.context_loader.assert_called_once_with('apprenticeship', 265)
                messages = self.client.chat.completions.create.call_args.kwargs['messages']
                self.assertIn('company_name: Example Company', messages[1]['content'])
                self.assertIn('employer_name: Example Manager', messages[1]['content'])
                self.assertIn('Synthetic uploaded evidence.', messages[1]['content'])
                self.assertIn(self.submission['learningReflection'], messages[1]['content'])
                self.assertEqual(text, 'Synthetic feedback.')
                self.assertEqual(meta['evidenceFiles'], [{'filename': 'example.txt', 'readable': True}])
                if prompt:
                    self.assertTrue(messages[0]['content'].startswith(prompt))

    def test_monthly_feedback_reuses_one_context_read_for_both_sections(self):
        self.submission['monthlySections'] = {
            part: [{'step': step, 'title': part, 'entries': [{'label': 'Answer', 'text': part + ' evidence'}]}]
            for part, step in (('assignment', 2), ('reflection', 5))
        }
        with patch.object(ai_marking, '_complete', side_effect=['Assignment draft.', 'Reflection draft.']) as complete:
            text, _meta = ai_marking.generate_monthly_feedback(self.submission)
        self.context_loader.assert_called_once_with('apprenticeship', 265)
        self.assertEqual(complete.call_count, 2)
        for call in complete.call_args_list:
            self.assertIn('company_name: Example Company', call.args[0])
            self.assertIn('employer_name: Example Manager', call.args[1])
        self.assertIn('Synthetic uploaded evidence.', complete.call_args_list[0].args[1])
        self.assertIn('Assignment draft.', complete.call_args_list[1].args[1])
        self.assertIn('Assignment draft.', text)
        self.assertIn('Reflection draft.', text)

    def test_lookup_failure_stops_generation_before_calling_model(self):
        self.context_loader.side_effect = RuntimeError('Context unavailable.')
        with self.assertRaisesRegex(RuntimeError, 'Context unavailable'):
            ai_marking.generate_marking_feedback(self.submission)
        self.client.chat.completions.create.assert_not_called()

    def raw_view(self, view):
        while hasattr(view, '__wrapped__'):
            view = view.__wrapped__
        return view

    def test_denied_submission_does_not_read_employer_or_generate(self):
        denied = JsonResponse({'error': 'Not found.'}, status=404)
        request = RequestFactory().post('/ai-feedback', {}, content_type='application/json')
        with patch.object(ai_marking, '_load_scoped_submission', return_value=(None, denied)):
            response = self.raw_view(ai_marking.coach_marking_ai_feedback)(request, 'submission-1')
        self.assertIs(response, denied)
        self.context_loader.assert_not_called()
        self.client.chat.completions.create.assert_not_called()

    def test_opening_prompt_does_not_load_employer_context(self):
        request = RequestFactory().get('/ai-prompt')
        with patch.object(ai_marking, '_load_scoped_submission', return_value=(self.submission, None)), \
                patch.object(ai_marking, '_is_assignment', return_value=True):
            response = self.raw_view(ai_marking.coach_marking_ai_prompt)(request, 'submission-1')
        self.assertEqual(response.status_code, 200)
        self.context_loader.assert_not_called()
        self.client.chat.completions.create.assert_not_called()

    def test_browser_cannot_replace_the_saved_learners_context(self):
        request = RequestFactory().post('/ai-feedback', {
            'learnerId': 999, 'company_name': 'Other Company',
            'employer_context': {'company_name': 'Other Company'},
        }, content_type='application/json')
        with patch.object(ai_marking, '_load_scoped_submission', return_value=(self.submission, None)), \
                patch.object(ai_marking, '_is_assignment', return_value=True):
            response = self.raw_view(ai_marking.coach_marking_ai_feedback)(request, 'submission-1')
        self.assertEqual(response.status_code, 200)
        self.context_loader.assert_called_once_with('apprenticeship', 265)
        messages = self.client.chat.completions.create.call_args.kwargs['messages']
        self.assertIn('company_name: Example Company', messages[1]['content'])
        self.assertNotIn('Other Company', messages[1]['content'])
