import asyncio
from io import BytesIO
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import quote

from django.test import RequestFactory, SimpleTestCase, override_settings

from .subject_content import build_material
from .subject_files import stream_pdf
from . import canonical_learning
from .student_activity import source_material_file, subject_file, start_subject_attempt, _local_pdf_urls


@override_settings(KBC_LMS_SCHEMA_URL='https://example.org/wp-json/kbc-lms/v1/all-students-schema')
class SubjectFileTests(SimpleTestCase):
    def test_starting_a_pdf_attempt_resolves_attachments_without_a_server_error(self):
        original = 'https://example.org/wp-json/kbc-lms/v1/material/10/view?attachment_id=9&token=test-token'
        wrapper = 'https://view.officeapps.live.com/op/embed.aspx?src=' + quote(original, safe='')
        schema = {'content_type': 'pdf', 'iframe_url': wrapper, 'source': {'attachments': [
            {'attachment_id': 9, 'filename': 'Reading.pdf', 'mime_type': 'application/pdf'}]}}
        stored = {'title': 'Reading', 'learner_name': 'Learner', 'reading_url': wrapper,
                  '_source': {'activity_id': 10, '_material_schema': schema}}
        for archive in ('', '_legacy_files/9/Reading.pdf'):
            with self.subTest(archive=archive), \
                    patch('login.permissions._auth_gate_enabled', return_value=True), \
                    patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='learner', subject_id=123)), \
                    patch('learner_api.student_activity._owned_material', return_value=(77, stored)), \
                    patch('learner_api.media_proxy._legacy_attachment_upload_path', return_value=archive) as resolve, \
                    patch('learner_api.subject_store.start', return_value='attempt') as start:
                response = start_subject_attempt(RequestFactory().post(
                    '/', data='{}', content_type='application/json'), kind='apprenticeship',
                                                 pk=123, group_id=500, activity_id=10)
                self.assertEqual(response.status_code, 201)
                payload = json.loads(response.content)
                expected = ('/curriculum_api/curriculum/uploads/' + archive if archive else
                            '/learner_api/student-activity/apprenticeship/123/500/10/files/9/')
                self.assertEqual(payload['definition']['media'][0]['url'], expected)
                self.assertTrue(payload['definition']['has_reading'])
                self.assertNotIn('test-token', response.content.decode())
                resolve.assert_called_once_with('9')
                start.assert_called_once()

    def test_original_pdf_is_extracted_from_office_without_losing_its_token(self):
        original = 'https://example.org/wp-json/kbc-lms/v1/material/10/view?attachment_id=9&token=test-token'
        wrapper = 'https://view.officeapps.live.com/op/embed.aspx?src=' + quote(original, safe='')
        schema = {'content_type': 'pdf', 'iframe_url': wrapper, 'source': {'attachments': [
            {'attachment_id': 9, 'filename': 'Reading.pdf', 'mime_type': 'application/pdf'}]}}
        material = build_material({'title': 'Reading', '_source': {}}, schema)
        self.assertEqual(material['media'][0]['url'], original)
        self.assertEqual(material['media'][0]['kind'], 'pdf')
        self.assertTrue(material['has_reading'])
        public = _local_pdf_urls(material, 'apprenticeship', 123, 500, 10)
        self.assertEqual(public['media'][0]['url'], '/learner_api/student-activity/apprenticeship/123/500/10/files/9/')
        self.assertNotIn('test-token', json.dumps(public))

    def test_office_documents_and_external_sources_keep_their_existing_viewer(self):
        for kind, original in [('docx', 'https://example.org/file?attachment_id=9'), ('pdf', 'https://other.example.org/file?attachment_id=9')]:
            wrapper = 'https://view.officeapps.live.com/op/embed.aspx?src=' + quote(original, safe='')
            material = build_material({'title': 'Document', '_source': {}}, {'content_type': kind, 'iframe_url': wrapper})
            self.assertEqual(material['media'][0]['url'], wrapper)
            self.assertEqual(material['media'][0]['kind'], 'document')

    def test_only_an_attachment_in_the_owned_activity_can_be_downloaded(self):
        stored = {'reading_url': 'https://example.org/pdf?attachment_id=9'}
        with patch('login.permissions._auth_gate_enabled', return_value=True), \
                patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='learner', subject_id=123)), \
                patch('learner_api.student_activity.canonical_learning.require_profile', return_value={'id': 17}), \
                patch('learner_api.student_activity._owned_material', return_value=(77, stored)) as owned, \
                patch('learner_api.media_proxy._legacy_attachment_upload_path',
                      return_value='_legacy_files/9/Reading.pdf') as resolve:
            request = RequestFactory().get('/')
            response = subject_file(request, kind='apprenticeship', pk=123, group_id=500,
                                    activity_id=10, attachment_id=9)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response['Location'],
                             '/curriculum_api/curriculum/uploads/_legacy_files/9/Reading.pdf')
            owned.assert_called_once_with('apprenticeship', 123, 500, 10, demo_preview=True)
            self.assertEqual(subject_file(request, kind='apprenticeship', pk=123, group_id=500, activity_id=10, attachment_id=99).status_code, 404)
            self.assertEqual(subject_file(request, kind='apprenticeship', pk=124, group_id=500, activity_id=10, attachment_id=9).status_code, 404)
            resolve.assert_called_once_with('9')

    def test_missing_canonical_profile_returns_conflict_before_file_reads(self):
        error = canonical_learning.ServiceError(
            'The learner is not linked to the consolidated learning record.',
            'ssot_identity_required', 409,
        )
        request = RequestFactory().get('/')
        account = SimpleNamespace(role='learner', subject_id=123)
        with patch('login.permissions._auth_gate_enabled', return_value=True), \
                patch('login.permissions.authenticate_request', return_value=account), \
                patch('learner_api.student_activity.canonical_learning.require_profile', side_effect=error), \
                patch('learner_api.student_activity._owned_material') as owned:
            source = source_material_file(
                request, kind='apprenticeship', pk=123, group_id=500, activity_id=10,
            )
            subject = subject_file(
                request, kind='apprenticeship', pk=123, group_id=500,
                activity_id=10, attachment_id=9,
            )
        self.assertEqual(source.status_code, 409)
        self.assertEqual(subject.status_code, 409)
        self.assertEqual(json.loads(source.content)['error'], str(error))
        self.assertEqual(json.loads(subject.content)['error'], str(error))
        owned.assert_not_called()

    def test_stream_returns_pdf_bytes_and_closes_upstream(self):
        upstream = BytesIO(b'%PDF-test')
        upstream.headers = {'Content-Type': 'application/pdf', 'Content-Length': '9'}
        upstream.status = 200
        with patch('learner_api.subject_files.urllib.request.build_opener') as opener:
            opener.return_value.open.return_value = upstream
            response = stream_pdf(RequestFactory().get('/'), 'https://example.org/file')
        async def consume():
            return b''.join([chunk async for chunk in response.streaming_content])
        self.assertEqual(asyncio.run(consume()), b'%PDF-test')
        self.assertTrue(upstream.closed)
        self.assertEqual(response['Content-Type'], 'application/pdf')

    def test_login_html_and_untrusted_hosts_cannot_masquerade_as_pdfs(self):
        with patch('learner_api.subject_files.urllib.request.build_opener') as opener:
            self.assertEqual(stream_pdf(RequestFactory().get('/'), 'https://other.example.org/file').status_code, 404)
            opener.assert_not_called()
            upstream = MagicMock(headers={'Content-Type': 'text/html'})
            opener.return_value.open.return_value = upstream
            self.assertEqual(stream_pdf(RequestFactory().get('/'), 'https://example.org/file').status_code, 502)
            upstream.close.assert_called_once()
