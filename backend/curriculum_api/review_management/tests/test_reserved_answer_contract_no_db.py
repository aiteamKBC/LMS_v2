"""The internal FK routing column must not change public answer dictionaries."""
from unittest.mock import patch
from django.test import SimpleTestCase
from curriculum_api.review_management.infrastructure import instance_rows as rows


class AnswerContractTests(SimpleTestCase):
    def setUp(self):
        self.answer={'id':'A','review_instance_id':'I','field_id':'F','answer':None,
                     'review_template_id':'T','answered_at':None,'answered_by':'original'}
        self.stored={**self.answer,'catalogue_field_id':'F'}

    def test_single_instance_answer_contract(self):
        with patch.object(rows,'fetch_all',return_value=[self.stored]):
            self.assertEqual(rows.get_review_instance_answers('I'),{'F':self.answer})
        self.assertEqual(self.stored['catalogue_field_id'],'F')

    def test_exact_writer_lookup_preserves_old_shape(self):
        for record in (self.answer,self.stored):
            with patch.object(rows,'fetch_all',return_value=[record]):
                self.assertEqual(rows.find_review_instance_answer_rows('I','F'),[self.answer])

    def test_bulk_answer_contract(self):
        with patch.object(rows,'_fetch_rows_in',return_value=[self.stored]):
            self.assertEqual(rows._rows_by_instance(rows.REVIEW_INSTANCE_ANSWERS_TABLE,['I'],'field_id'),{'I':{'F':self.answer}})
