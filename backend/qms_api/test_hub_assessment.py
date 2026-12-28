"""Pure contract tests. Synthetic criteria are not approved production forms."""
from copy import deepcopy
import json
import unittest

from .hub_assessment import (
    AssessmentUnavailable, InvalidAssessment, analysis_messages,
    input_fingerprint, validate_definition, validate_result,
)


def fixture(kind='PR'):
    version, count = ('progress-review-unified-v3', 18) if kind == 'PR' else ('mcm-unified-v3', 15)
    definition = {'kind': kind, 'version': version, 'title': 'Synthetic test definition',
                  'evidenceInstructions': 'Synthetic instruction', 'rulesVersion': 'test-rules-1',
                  'criteria': [{'id': f'test-{index}', 'label': f'Synthetic criterion {index}',
                                'descriptors': {rag: 'Synthetic reference' for rag in ('gold', 'green', 'amber', 'red')},
                                'evidenceInstructions': 'Use the verified source',
                                'scores': [1, 2, 3, 4, 5] if kind == 'PR' or index == 0 else [1, 3, 5],
                                **({'deterministic': 'duration'} if index == 0 else {})}
                               for index in range(count)]}
    context = {'sessionId': 'synthetic-session', 'sourceVersion': 'evidence-1', 'model': 'test-provider',
               'sourceState': 'available', 'complete': True,
               'programme': {'id': 'synthetic-programme', 'version': '1', 'catalogueVersion': 'v1',
                             'relationshipReference': 'synthetic-enrolment', 'verified': True,
                             'ksbs': [{'id': 'ksb-1', 'code': 'K1', 'description': 'Synthetic KSB'}]},
               'evidence': [{'id': 'cue-1', 'text': 'An original synthetic passage.',
                             'speaker': 'Synthetic learner', 'timestamp': '00:01:02.500',
                             'sessionId': 'synthetic-session', 'sourceReference': 'synthetic-transcript'}],
               'deterministicResults': {'test-0': {'score': 5, 'explanation': 'Authoritative calculation',
                                                   'evidenceIds': ['cue-1'], 'rulesVersion': 'test-rules-1'}}}
    payload = {'formVersion': version, 'answers': [
        {'id': item['id'], 'score': 5, 'explanation': 'Authoritative calculation' if index == 0 else 'Supported judgement',
         'evidenceIds': ['cue-1'], 'limitations': []} for index, item in enumerate(definition['criteria'])],
        'ksbFindings': [{'id': 'ksb-1', 'status': 'evidenced', 'explanation': 'Synthetic example', 'evidenceIds': ['cue-1']}]}
    return definition, context, payload


class AssessmentContractTests(unittest.TestCase):
    def test_source_text_attribution_and_order_are_preserved(self):
        definition, context, payload = fixture()
        payload['answers'].reverse()
        original = deepcopy((definition, context, payload))
        result = validate_result(payload, definition, context)
        self.assertEqual([row['id'] for row in result['answers']], [row['id'] for row in definition['criteria']])
        self.assertEqual(result['answers'][1]['evidence'][0], context['evidence'][0])
        self.assertEqual(result['answers'][1]['origin'], 'ai-suggestion')
        self.assertFalse(result['ksbFindings'][0]['formalSignOff'])
        self.assertEqual((definition, context, payload), original)
        result['answers'][1]['evidence'][0]['text'] = 'changed output'
        self.assertEqual(context['evidence'][0]['text'], 'An original synthetic passage.')

    def test_pr_all_scores_have_the_requested_status(self):
        definition, context, payload = fixture()
        for score, rag, status in [(5, 'green', 'Met'), (4, 'green', 'Met'),
                                    (3, 'amber', 'Partially met'), (2, 'amber', 'Partially met'),
                                    (1, 'red', 'Not met')]:
            with self.subTest(score=score):
                payload['answers'][1]['score'] = score
                answer = validate_result(payload, definition, context)['answers'][1]
                self.assertEqual((answer['rag'], answer['status']), (rag, status))

    def test_mcm_rejects_intermediate_scores_outside_duration(self):
        definition, context, payload = fixture('MCM')
        for score in (2, 4, 0, 6, True, '5', None):
            with self.subTest(score=score):
                payload['answers'][1]['score'] = score
                with self.assertRaises(InvalidAssessment):
                    validate_result(payload, definition, context)

    def test_mcm_duration_uses_authoritative_intermediate_outcome(self):
        definition, context, payload = fixture('MCM')
        context['deterministicResults']['test-0'].update(score=4, rag='amber', status='Configured duration outcome')
        payload['answers'][0]['score'] = 4
        answer = validate_result(payload, definition, context)['answers'][0]
        self.assertEqual((answer['score'], answer['rag'], answer['status']), (4, 'amber', 'Configured duration outcome'))
        del context['deterministicResults']['test-0']['rag']
        with self.assertRaises(AssessmentUnavailable):
            validate_result(payload, definition, context)

    def test_mcm_no_requires_empty_evidence_and_limitations(self):
        definition, context, payload = fixture('MCM')
        answer = payload['answers'][1]
        answer['score'] = 1
        with self.assertRaises(InvalidAssessment):
            validate_result(payload, definition, context)
        answer['evidenceIds'] = []
        with self.assertRaises(InvalidAssessment):
            validate_result(payload, definition, context)
        answer['limitations'] = ['Not established by the supplied sources; this does not prove coach failure.']
        self.assertEqual(validate_result(payload, definition, context)['answers'][1]['status'], 'No')

    def test_unknown_duplicate_and_missing_criteria_are_rejected(self):
        for change in ('unknown', 'duplicate', 'missing'):
            with self.subTest(change=change):
                definition, context, payload = fixture()
                if change == 'unknown':
                    payload['answers'][1]['id'] = 'invented'
                elif change == 'duplicate':
                    payload['answers'].append(deepcopy(payload['answers'][1]))
                else:
                    payload['answers'].pop()
                with self.assertRaises(InvalidAssessment):
                    validate_result(payload, definition, context)

    def test_unknown_or_duplicate_evidence_ids_are_rejected(self):
        for references in (['fabricated'], ['cue-1', 'cue-1'], [{'quote': 'invented'}]):
            with self.subTest(references=references):
                definition, context, payload = fixture()
                payload['answers'][1]['evidenceIds'] = references
                with self.assertRaises(InvalidAssessment):
                    validate_result(payload, definition, context)

    def test_model_cannot_return_fabricated_quotes_or_signatures(self):
        for field in ('quote', 'speaker', 'timestamp', 'signature'):
            with self.subTest(field=field):
                definition, context, payload = fixture()
                payload['answers'][1][field] = 'fabricated'
                with self.assertRaises(InvalidAssessment):
                    validate_result(payload, definition, context)

    def test_foreign_session_evidence_is_rejected(self):
        definition, context, payload = fixture()
        context['evidence'][0]['sessionId'] = 'another-session'
        with self.assertRaises(InvalidAssessment):
            validate_result(payload, definition, context)

    def test_failed_incomplete_empty_sources_are_unavailable(self):
        for change in ({'sourceState': 'failed'}, {'complete': False}, {'evidence': []}):
            with self.subTest(change=change):
                definition, context, payload = fixture()
                context.update(change)
                with self.assertRaises(AssessmentUnavailable):
                    validate_result(payload, definition, context)

    def test_ambiguous_programme_and_missing_version_are_rejected(self):
        for change in ({'verified': False}, {'version': ''}, {'relationshipReference': ''}):
            with self.subTest(change=change):
                definition, context, payload = fixture()
                context['programme'].update(change)
                with self.assertRaises((AssessmentUnavailable, InvalidAssessment)):
                    validate_result(payload, definition, context)

    def test_catalogue_does_not_permit_foreign_ksb_or_unsupported_mapping(self):
        for change in ({'id': 'other-programme-ksb'}, {'evidenceIds': []}, {'status': 'signed'}):
            with self.subTest(change=change):
                definition, context, payload = fixture()
                payload['ksbFindings'][0].update(change)
                with self.assertRaises(InvalidAssessment):
                    validate_result(payload, definition, context)

    def test_model_cannot_override_deterministic_scores_or_explanation(self):
        for change in ({'score': 1}, {'explanation': 'Model invented timing'}, {'evidenceIds': []}):
            with self.subTest(change=change):
                definition, context, payload = fixture()
                payload['answers'][0].update(change)
                with self.assertRaises(InvalidAssessment):
                    validate_result(payload, definition, context)

    def test_missing_or_outdated_deterministic_rules_block_analysis(self):
        for missing in (True, False):
            definition, context, _ = fixture()
            if missing:
                context['deterministicResults'] = {}
            else:
                context['deterministicResults']['test-0']['rulesVersion'] = 'outdated'
            with self.assertRaises(AssessmentUnavailable):
                analysis_messages(definition, context)

    def test_definition_has_exact_count_unique_ids_and_original_descriptors(self):
        for kind in ('PR', 'MCM'):
            definition, _, _ = fixture(kind)
            self.assertEqual(validate_definition(definition), definition)
            definition['criteria'].pop()
            with self.assertRaises(InvalidAssessment):
                validate_definition(definition)

    def test_output_must_use_same_form_version(self):
        definition, context, payload = fixture()
        payload['formVersion'] = 'old-version'
        with self.assertRaises(InvalidAssessment):
            validate_result(payload, definition, context)

    def test_changed_inputs_invalidate_fingerprint(self):
        definition, context, _ = fixture()
        original = input_fingerprint(definition, context)
        self.assertEqual(original, input_fingerprint(deepcopy(definition), deepcopy(context)))
        for key in ('sessionId', 'sourceVersion', 'model'):
            updated = deepcopy(context)
            updated[key] = 'changed'
            if key == 'sessionId':
                updated['evidence'][0]['sessionId'] = 'changed'
            self.assertNotEqual(original, input_fingerprint(definition, updated))
        updated = deepcopy(context)
        updated['programme']['ksbs'][0]['description'] = 'Changed catalogue'
        self.assertNotEqual(original, input_fingerprint(definition, updated))

    def test_long_evidence_is_not_silently_truncated(self):
        definition, context, _ = fixture()
        original = 'Synthetic evidence. ' * 10000 + 'FINAL PASSAGE'
        context['evidence'][0]['text'] = original
        messages = analysis_messages(definition, context)
        self.assertEqual(json.loads(messages[1]['content'])['session']['evidence'][0]['text'], original)


if __name__ == '__main__':
    unittest.main()
