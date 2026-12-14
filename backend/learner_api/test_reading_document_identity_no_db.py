"""Pure notebook document verification; storage and database I/O prohibited."""
import copy
import hashlib
from unittest.mock import patch
from django.test import SimpleTestCase
from learner_api import reading_document_identity as identity
from learner_api.reading_workspaces import document_version, reading_document_version

DATA = b'%PDF-synthetic document bytes'
DIGEST = hashlib.sha256(DATA).hexdigest()
URL = '/curriculum_api/curriculum/uploads/_wordpress_files/location/book.pdf'
SOURCE = 'https://example.invalid/original.pdf'


class ReadingDocumentIdentityTests(SimpleTestCase):
    def setUp(self):
        self.open = self.enterContext(patch.object(identity.upload_storage, 'open_stream', side_effect=lambda _path: (iter([DATA[:9], DATA[9:]]), len(DATA), 'application/pdf')))
        self.reading = {'resourceUrl': URL, 'files': [{'url': URL}],
                        'contentHtml': f'<p>Orientation.</p><a href="{SOURCE}">Original</a>',
                        'notebookSourceFiles': [{'url': SOURCE, 'role': 'primary_download', 'sha256': DIGEST}]}

    def test_uses_existing_checksum_only_after_verifying_the_current_served_bytes(self):
        before = copy.deepcopy(self.reading)
        self.assertEqual(reading_document_version(self.reading), DIGEST)
        self.open.assert_called_once_with(f'{identity.COMPONENT_UPLOAD_ROOT}/_wordpress_files/location/book.pdf')
        self.assertEqual(self.reading, before)

    def test_rechecks_every_request_and_refuses_replaced_or_truncated_documents(self):
        self.assertEqual(reading_document_version(self.reading), DIGEST)
        self.open.side_effect = lambda _path: (iter([b'replacement']), 11, 'application/pdf')
        self.assertIsNone(reading_document_version(self.reading))
        self.open.side_effect = lambda _path: (iter([DATA]), len(DATA) + 1, 'application/pdf')
        self.assertIsNone(reading_document_version(self.reading))

    def test_unknown_ambiguous_and_external_sources_fail_before_storage_access(self):
        cases = [
            {'notebookSourceFiles': []}, {'notebookSourceFiles': self.reading['notebookSourceFiles'] * 2},
            {'resourceUrl': SOURCE}, {'resourceUrl': URL + '?revision=guessed'},
            {'resourceUrl': '/curriculum_api/curriculum/uploads/%2e%2e/book.pdf'},
            {'files': [{'url': URL}, {'url': '/another.pdf'}]},
            {'contentHtml': '<a href="https://example.invalid/other.pdf">Other reading</a>'},
            {'contentHtml': '<iframe src="/another.pdf"></iframe>'},
            {'notebookSourceFiles': [{'url': SOURCE, 'role': 'primary_download', 'sha256': 'invented'}]},
        ]
        for change in cases:
            with self.subTest(change=change):
                self.assertIsNone(reading_document_version({**self.reading, **change}))
        self.open.assert_not_called()

    def test_storage_failure_or_missing_bytes_does_not_enable_a_notebook(self):
        self.open.side_effect = identity.upload_storage.UploadStorageUnavailable
        self.assertIsNone(reading_document_version(self.reading))
        self.open.side_effect = None
        self.open.return_value = None
        self.assertIsNone(reading_document_version(self.reading))

    def test_historical_authored_html_version_is_unchanged(self):
        content = '<p>Original authored guide.</p>'
        self.assertEqual(reading_document_version({'contentHtml': content}), document_version(content))
        self.open.assert_not_called()
