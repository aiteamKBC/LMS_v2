"""Quality completion rules without database or external services."""
from copy import deepcopy
from unittest import TestCase

from .quality_form_definition import clean_answers
from .quality_review_template import InvalidReview


class QualityFormCompletionTests(TestCase):
    def setUp(self):
        self.definition = {'reviewType': 'FORM_MONTHLY_COACHING', 'sections': [{
            'id': 'observation', 'screenshots': False, 'criteria': [{
                'id': 'criterion-1', 'type': 'rating', 'required': True,
            }],
        }]}
        self.form = {
            'header': {'employer': 'Employer', 'programme': 'Programme', 'activityDate': '2026-11-30',
                       'startDate': '2026-11-01', 'endDate': '2026-12-01'},
            'criteria': {'criterion-1': {'rating': 'green', 'evidence': 'Observed during the session.'}},
            'images': {}, 'actions': [], 'sources': ['recording'],
        }

    def test_completed_save_requires_each_visible_detail_and_one_source(self):
        self.assertEqual(clean_answers(self.form, 'completed', self.definition, enforce_completion_details=True)['sources'], ['recording'])
        for key in self.form['header']:
            with self.subTest(key=key):
                form = deepcopy(self.form)
                form['header'][key] = '  '
                with self.assertRaisesRegex(InvalidReview, 'Complete .* before completing'):
                    clean_answers(form, 'completed', self.definition, enforce_completion_details=True)
        form = deepcopy(self.form)
        form['sources'] = []
        with self.assertRaisesRegex(InvalidReview, 'at least one evidence source'):
            clean_answers(form, 'completed', self.definition, enforce_completion_details=True)

    def test_draft_and_historical_completed_pdf_keep_partial_details(self):
        form = deepcopy(self.form)
        form['header'] = {}
        form['sources'] = []
        self.assertEqual(clean_answers(form, 'draft', self.definition, enforce_completion_details=True)['sources'], [])
        self.assertEqual(clean_answers(form, 'completed', self.definition, enforce_completion_details=False)['header']['employer'], '')

    def test_teaching_requires_only_visible_details_and_source(self):
        definition = {**self.definition, 'reviewType': 'FORM_TEACHING'}
        form = deepcopy(self.form)
        form['header']['employer'] = form['header']['startDate'] = form['header']['endDate'] = ''
        with self.assertRaisesRegex(InvalidReview, 'Employer'):
            clean_answers(form, 'completed', definition, enforce_completion_details=True)
        self.assertEqual(clean_answers(form, 'completed', definition, enforce_completion_details=True, teaching=True)['sources'], ['recording'])
        form['header']['programme'] = ''
        with self.assertRaisesRegex(InvalidReview, 'Programme'):
            clean_answers(form, 'completed', definition, enforce_completion_details=True, teaching=True)
