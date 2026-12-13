"""Real document parsing without storage, database or paid AI calls."""
import io
import os
from types import SimpleNamespace
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase, override_settings
from django.urls import path
from docx import Document
import pymupdf

from learner_api.assignment_answer_import import import_assignment_answer
from coach_api.marking_parts import monthly_sections

urlpatterns = [path('answer/<str:kind>/<int:pk>/', import_assignment_answer)]


@override_settings(ROOT_URLCONF=__name__, MIDDLEWARE=['django.middleware.csrf.CsrfViewMiddleware'], ALLOWED_HOSTS=['testserver'])
class AssignmentAnswerImportTests(SimpleTestCase):
    def setUp(self):
        auth = patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='learner', subject_id=1))
        self.auth = auth.start()
        self.addCleanup(auth.stop)
        env = patch.dict(os.environ, {'LEARNER_API_REQUIRE_AUTH': '1'})
        env.start()
        self.addCleanup(env.stop)
        self.client = Client(enforce_csrf_checks=True)

    def post_file(self, file, kind='commercial', pk=1, csrf=True):
        url = f'/answer/{kind}/{pk}/'
        headers = {}
        if csrf:
            prepared = self.client.get(url)
            if prepared.status_code != 200:
                return prepared
            headers['HTTP_X_CSRFTOKEN'] = prepared.json()['csrfToken']
        return self.client.post(url, {'file': file}, **headers)

    def word_file(self):
        document = Document()
        document.add_paragraph('TEST ONLY: the imported answer remains editable for the learner and visible to their coach.')
        buffer = io.BytesIO()
        document.save(buffer)
        return SimpleUploadedFile('answer.docx', buffer.getvalue())

    def test_both_learner_types_read_word_without_storing_an_attachment(self):
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind), patch('learner_api.evidence_storage.upload_to_quarantine', side_effect=AssertionError('No evidence upload')):
                response = self.post_file(self.word_file(), kind)
                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertIn('the imported answer remains editable', result['answerText'])
                self.assertEqual(result['filename'], 'answer.docx')
                self.assertNotIn('id', result)
                self.assertEqual(response['Cache-Control'], 'no-store')
                sections = monthly_sections({'activity_type': 'assignment', 'full_submission': {
                    'assignmentAnswer': result['answerText'], 'monthlyAssignment': {'version': 2}}})
                entries = [entry for section in sections['assignment'] for entry in section['entries']]
                self.assertIn({'label': 'Assignment answer', 'text': result['answerText'], 'format': 'text'}, entries)

    def test_pdf_text_is_returned_without_ai_generation(self):
        document = pymupdf.open()
        document.new_page().insert_text((30, 50), 'TEST ONLY: This is a synthetic assignment answer with enough words to read directly.')
        data = document.tobytes()
        document.close()
        response = self.post_file(SimpleUploadedFile('answer.pdf', data, content_type='application/pdf'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('synthetic assignment answer', response.json()['answerText'])

    def test_missing_session_and_other_learner_are_denied(self):
        self.assertEqual(self.post_file(self.word_file(), pk=2).status_code, 404)
        self.auth.return_value = None
        self.assertEqual(self.post_file(self.word_file()).status_code, 401)

    def test_admin_can_read_and_unrelated_staff_cannot(self):
        self.auth.return_value = SimpleNamespace(role='admin')
        with patch('login.permissions.audit_admin_learner_action'):
            self.assertEqual(self.post_file(self.word_file()).status_code, 200)
        self.auth.return_value = SimpleNamespace(role='staff')
        with patch('login.permissions.coach_owns_learner', return_value=False), patch('login.permissions.staff_owns_learner', return_value=False):
            self.assertEqual(self.post_file(self.word_file()).status_code, 403)

    def test_post_requires_csrf(self):
        self.assertEqual(self.post_file(self.word_file(), csrf=False).status_code, 403)

    def test_invalid_file_and_kind_do_not_claim_success(self):
        self.assertEqual(self.post_file(SimpleUploadedFile('answer.exe', b'bad')).status_code, 400)
        self.assertEqual(self.post_file(SimpleUploadedFile('answer.docx', b'bad')).status_code, 422)
        self.assertEqual(self.post_file(SimpleUploadedFile('answer.pdf', b'')).status_code, 400)
        self.assertEqual(self.post_file(self.word_file(), kind='unknown').status_code, 400)

    def test_oversized_document_is_rejected_before_extraction(self):
        with patch('learner_api.assignment_answer_import.MAX_FILE_BYTES', 10), patch('learner_api.assignment_answer_import.extract_answer_text') as extract:
            response = self.post_file(SimpleUploadedFile('answer.pdf', b'x' * 11))
        self.assertEqual(response.status_code, 413)
        extract.assert_not_called()
