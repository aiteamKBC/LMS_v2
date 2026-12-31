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

    def test_direct_pdf_without_import_metadata_uses_verified_bytes(self):
        for metadata in ({}, {'notebookSourceFiles': None}, {'notebookSourceFiles': []}):
            reading = {'resourceUrl': URL, 'files': [{'url': URL}],
                       'contentHtml': f'<p>Reading guidance.</p><a href="{URL}">Read PDF</a>', **metadata}
            with self.subTest(metadata=metadata):
                before = copy.deepcopy(reading)
                self.assertEqual(reading_document_version(reading), DIGEST)
                self.assertEqual(reading, before)
        self.assertTrue(all(call.args == (f'{identity.COMPONENT_UPLOAD_ROOT}/_wordpress_files/location/book.pdf',)
                            for call in self.open.call_args_list))
        changed = b'%PDF-replaced direct reading'
        self.open.side_effect = lambda _path: (iter([changed[:2], changed[2:]]), len(changed), '')
        self.assertEqual(reading_document_version(reading), hashlib.sha256(changed).hexdigest())

    def test_direct_pdf_without_metadata_still_rejects_unsafe_or_ambiguous_references(self):
        reading = {'resourceUrl': URL, 'files': [{'url': URL}]}
        for url in [SOURCE, '//example.invalid' + URL, URL + '?version=1', URL + '#page=1',
                    URL.replace('location', '%2e%2e'), URL.replace('location', '%252e%252e'),
                    URL.replace('location', '%5c'), URL.replace('location', '%00')]:
            with self.subTest(url=url):
                self.assertIsNone(reading_document_version({'resourceUrl': url, 'files': [{'url': url}]}))
        for change in [{'files': [{'url': URL}, {'url': '/other.pdf'}]},
                       {'contentHtml': f'<a href="{SOURCE}">Unverified other document</a>'},
                       {'notebookSourceFiles': ''}, {'notebookSourceFiles': {}},
                       {'notebookSourceFiles': [{'url': URL, 'role': 'primary_download'}]},
                       {'notebookSourceFiles': [{'url': URL, 'role': 'primary_download', 'sha256': 'bad'}]}]:
            with self.subTest(change=change):
                self.assertIsNone(reading_document_version({**reading, **change}))
        self.assertIsNone(reading_document_version(reading, '/unassigned.pdf'))
        self.open.assert_not_called()

    def test_direct_pdf_without_metadata_requires_complete_pdf_bytes_and_closes_stream(self):
        reading = {'resourceUrl': URL}
        for data, size in [(DATA, len(DATA) + 1), (b'not PDF', 7), (b'', 0), (DATA, len(DATA))]:
            closed = []
            def chunks():
                try:
                    yield data[:2]
                    yield data[2:]
                finally:
                    closed.append(True)
            self.open.side_effect = None
            self.open.return_value = (chunks(), size, 'application/pdf')
            self.assertEqual(reading_document_version(reading), DIGEST if size == len(DATA) else None)
            self.assertEqual(closed, [True])
        self.open.return_value = None
        self.assertIsNone(reading_document_version(reading))
        self.open.side_effect = OSError
        self.assertIsNone(reading_document_version(reading))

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
        self.open.side_effect = OSError
        self.assertIsNone(reading_document_version(self.reading))
        self.open.side_effect = None
        self.open.return_value = None
        self.assertIsNone(reading_document_version(self.reading))

    def test_historical_authored_html_version_is_unchanged(self):
        content = '<p>Original authored guide.</p>'
        self.assertEqual(reading_document_version({'contentHtml': content}), document_version(content))
        self.open.assert_not_called()

    def test_embedded_pdf_hashes_current_storage_bytes_not_the_authored_hostname(self):
        for tag, attr in [('iframe', 'src'), ('object', 'data'), ('embed', 'src')]:
            for origin in ['', 'https://lms.kentbusinesscollege.org']:
                reading = {'contentHtml': f'<p>Guidance</p><{tag} {attr}="{origin}{URL}#view=Fit&amp;navpanes=0"></{tag}>'}
                with self.subTest(tag=tag, origin=origin):
                    before = copy.deepcopy(reading)
                    self.assertEqual(reading_document_version(reading), DIGEST)
                    self.assertEqual(reading, before)
        self.assertTrue(all(call.args == (f'{identity.COMPONENT_UPLOAD_ROOT}/_wordpress_files/location/book.pdf',)
                            for call in self.open.call_args_list))

    def test_embedded_version_changes_when_file_is_replaced_at_the_same_path(self):
        reading = {'contentHtml': f'<iframe src="{URL}"></iframe>'}
        self.assertEqual(reading_document_version(reading), DIGEST)
        changed = b'%PDF-replacement'
        self.open.side_effect = lambda _path: (iter([changed]), len(changed), '')
        self.assertEqual(reading_document_version(reading), hashlib.sha256(changed).hexdigest())

    def test_embedded_ambiguous_and_untrusted_sources_never_open_storage(self):
        for url in ['https://other.invalid' + URL, '//lms.kentbusinesscollege.org' + URL,
                    URL + '?version=1', URL.replace('location', '%2e%2e'),
                    URL.replace('location', '%252e%252e'), URL.replace('location', '..'),
                    URL.replace('location', '%5c'), URL.replace('location', '%00')]:
            with self.subTest(url=url):
                self.assertIsNone(reading_document_version({'contentHtml': f'<iframe src="{url}"></iframe>'}))
        html = f'<iframe src="{URL}"></iframe>'
        for change in [{'contentHtml': html + f'<iframe src="{URL.replace("book", "other")}"></iframe>'},
                       {'contentHtml': html, 'resourceUrl': '/unverified.pdf'},
                       {'contentHtml': html, 'notebookSourceFiles': 'invalid'}]:
            self.assertIsNone(reading_document_version(change))
        self.open.assert_not_called()

    def test_mixed_media_duplicate_embeds_and_legacy_metadata_verify_existing_bytes(self):
        html = f'<iframe src="{URL}"></iframe>'
        for reading in [{'contentHtml': html * 2},
                        {'contentHtml': html + '<iframe src="https://video.invalid"></iframe>'},
                        {'contentHtml': html + '<a href="/supplementary.pptx">Slides</a>'},
                        {'contentHtml': html, 'resourceUrl': URL},
                        {'contentHtml': html, 'notebookSourceFiles': [{'url': URL, 'role': 'case_download', 'sha256': DIGEST}]}]:
            self.assertEqual(reading_document_version(reading), DIGEST)

    def test_selected_document_cannot_escape_authorised_embeds_or_borrow_another_version(self):
        other = URL.replace('book', 'walkthrough')
        reading = {'contentHtml': f'<iframe src="{URL}"></iframe><iframe src="{other}"></iframe>'}
        first = reading_document_version(reading, URL)
        second = reading_document_version(reading, other)
        self.assertRegex(first, r'^[0-9a-f]{64}$')
        self.assertNotEqual(first, second)  # Even identical bytes at separate document paths.
        self.assertEqual(first, reading_document_version({'contentHtml': f'<iframe src="{other}"></iframe><iframe src="{URL}"></iframe>'}, URL))
        self.open.reset_mock()
        self.assertIsNone(reading_document_version(reading, URL.replace('book', 'unassigned')))
        self.open.assert_not_called()
        self.open.side_effect = lambda _path: (iter([b'%PDF-replaced']), 13, '')
        self.assertNotEqual(first, reading_document_version(reading, URL))

    def test_embedded_source_metadata_must_match_actual_bytes(self):
        reading = {'contentHtml': f'<iframe src="{URL}"></iframe>',
                   'notebookSourceFiles': [{'url': URL, 'sha256': '0' * 64}]}
        self.assertIsNone(reading_document_version(reading))
        reading['notebookSourceFiles'][0]['sha256'] = 'bad'
        self.open.reset_mock()
        self.assertIsNone(reading_document_version(reading))
        self.open.assert_not_called()

    def test_embedded_missing_denied_truncated_or_non_pdf_data_remains_unsupported(self):
        reading = {'contentHtml': f'<iframe src="{URL}"></iframe>'}
        for opened in [None, (iter([DATA]), len(DATA) + 1, ''), (iter([b'not PDF']), 7, 'application/pdf'), (iter([]), 0, '')]:
            self.open.side_effect = None
            self.open.return_value = opened
            self.assertIsNone(reading_document_version(reading))
        for error in [PermissionError, OSError]:
            self.open.side_effect = error
            self.assertIsNone(reading_document_version(reading))
