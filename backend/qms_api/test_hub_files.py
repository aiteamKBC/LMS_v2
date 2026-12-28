"""Local S3 contract tests. All contents, object keys and responses are synthetic."""
import io
import json
from unittest.mock import patch

import boto3
from botocore.response import StreamingBody
from botocore.stub import Stubber
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings
from docx import Document

from .hub_assignments import UPLOAD, coursework, document_text
from .hub_files import preflight
from .hub_library import Library
from .management.commands.quality_library import Command


def word(text):
    doc = Document()
    doc.add_paragraph(text)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


@override_settings(STORAGE_BACKEND='s3', AWS_S3_STORAGE_BUCKET='synthetic-bucket',
                   AWS_S3_STORAGE_ENDPOINT_URL='', AZURE_STORAGE_ACCOUNT='example',
                   AZURE_CURRICULUM_CONTAINER='lessons', AZURE_APPROVED_CONTAINER='approved')
class FileTests(SimpleTestCase):
    def setUp(self):
        client = boto3.client('s3', region_name='eu-west-2', endpoint_url='https://s3.invalid',
                              aws_access_key_id='synthetic', aws_secret_access_key='synthetic')
        self.stub = Stubber(client)
        self.stub.activate()
        self.addCleanup(self.stub.deactivate)
        self.addCleanup(self.stub.assert_no_pending_responses)
        self.enterContext(patch('config.blob_storage.s3_client', return_value=client))
        self.enterContext(patch('curriculum_api.upload_storage.open_stream',
                                side_effect=AssertionError('No local file fallback')))
        self.db = self.enterContext(patch('qms_api.hub_library.HubMaterial.objects'))
        self.db.in_bulk.return_value = {}
        self.solution = dict(fileName='Model solution.docx', url=UPLOAD+'mod/task/solution.docx')
        self.topic = dict(id='1', question='Budget forecast', instructions='', resources=[self.solution])
        self.row = dict(programme='p', module='mod', component='task', week='week',
                        config={}, outcomes=[], mappings=[])

    def location(self, key):
        return dict(Bucket='synthetic-bucket', Key='example/'+key)

    def queue(self, key, data, *, changed=False, head_only=False, already_checked=False):
        address = self.location(key)
        meta = dict(ContentLength=len(data), ETag='"first"')
        if key.startswith('lessons/'):
            if not already_checked:
                self.stub.add_response('head_object', meta, address)
            if head_only:
                return
            request = dict(address, IfMatch=meta['ETag'], Range=f'bytes=0-{len(data)-1}')
        else:
            from learner_api.assignment_content import MAX_DOWNLOAD
            request = dict(address, Range=f'bytes=0-{MAX_DOWNLOAD}')
        if changed:
            self.stub.add_client_error('get_object', 'PreconditionFailed', http_status_code=412,
                                       expected_params=request)
            return
        self.stub.add_response('get_object', dict(meta, Body=StreamingBody(io.BytesIO(data), len(data))), request)
        if key.startswith('lessons/'):
            self.stub.add_response('head_object', meta, address)

    def test_only_owned_submission_and_exact_topic_in_memory(self):
        data = word('Private synthetic submission')
        self.queue('approved/owned/answer.docx', data)
        uploads = [('lessons/mod/task/solution.docx', word('Model solution for budgeting')),
                   ('lessons/mod/task/task.txt', b'Prepare your budget')]
        # The library checks all versions before looking up cached extracts.
        for key, content in uploads:
            self.queue(key, content, head_only=True)
        for key, content in uploads:
            self.queue(key, content, already_checked=True)
        self.topic['resources'].append(dict(fileName='Assignment brief.txt', url=UPLOAD+'mod/task/task.txt'))
        neighbour = dict(self.topic, id='2', question='Unrelated question')
        rec = dict(self.row, topic='1', submission='example', submitted_at='date', question='', answer='',
                   has_file=True, container='approved', blob_name='owned/answer.docx',
                   original_filename='answer.docx', size_bytes=len(data),
                   config={'assignmentTopics': [self.topic, neighbour]})
        meeting = dict(kind='MCM', ended=True, begins='date', lms=dict(
            booking='1', learner_key='2', graph_event_id='event', owner='coach', event_type='mcr',
            scheduled_date='date', enrolment_id=1, programme_id='p'))
        with patch('qms_api.hub_assignments.lms', return_value=[rec]), patch('qms_api.hub_library.lms', return_value=[]):
            group, = coursework(meeting, read_files=True, index=True)
        self.assertEqual(group['unavailable'], [])
        self.assertEqual([m['kind'] for m in group['materials']], ['submittedFile','brief','modelSolution','brief'])
        self.assertIn('Private synthetic submission', json.dumps(group))
        self.assertNotIn('Unrelated', json.dumps(group))
        cached = [m.content for m in self.db.bulk_create.call_args.args[0]]
        self.assertNotIn('Private synthetic submission', json.dumps(cached))
        self.assertIn('Model solution for budgeting', json.dumps(cached))

    def test_direct_copy_requires_matching_original_resource_and_topic(self):
        copy = dict(self.row, module='copy', component='new', copied_from_id='task', cutoff='cutoff')
        origin = dict(self.row, config={'assignmentTopics': [self.topic]})
        self.queue('lessons/mod/task/solution.docx', word('Model solution for topic one'))
        with patch('qms_api.hub_library.lms', return_value=[origin]) as read:
            materials, missing = Library(read_files=True).load([(copy, self.topic)])
            self.assertEqual(read.call_args.args[1], ['p', 'task', 'cutoff'])
            self.assertFalse(missing)
            self.assertEqual(materials[-1]['kind'], 'modelSolution')
            for topic in (dict(self.topic, id='2'), dict(self.topic, resources=[
                    dict(self.solution, url=UPLOAD+'mod/task/other.docx')])):
                self.assertEqual(Library(read_files=True).load([(copy, topic)])[1], ['modelSolution'])
            read.return_value = []
            self.assertEqual(Library(read_files=True).load([(copy, self.topic)])[1], ['modelSolution'])

    def test_changed_file_or_denied_read_cannot_be_indexed_as_a_solution(self):
        key = 'lessons/mod/task/solution.docx'
        self.queue(key, b'sample', changed=True)
        self.stub.add_client_error('head_object', 'AccessDenied', http_status_code=403,
                                   expected_params=self.location(key))
        for issue in ('version_changed', 'access_denied'):
            lib = Library(read_files=True)
            materials, missing = lib.load([(self.row, self.topic)])
            self.assertEqual(missing, ['modelSolution'])
            self.assertEqual(lib.counts[issue], 1)
            self.assertNotIn('modelSolution', [m['kind'] for m in materials])

    def test_unverified_submission_never_downloaded(self):
        for container, key in [('quarantine', 'work'), ('approved', '../other')]:
            self.assertEqual(document_text(dict(has_file=True, original_filename='work.docx',
                                               container=container, blob_name=key, size_bytes=8)), '')

    @override_settings(AWS_S3_STORAGE_ENDPOINT_URL='invalid')
    def test_invalid_endpoint_stops_before_aws_or_indexing(self):
        with patch('boto3.Session') as aws, patch('qms_api.hub_library.index_lessons') as index:
            with self.assertRaisesMessage(CommandError, 'AWS_S3_STORAGE_ENDPOINT_URL'):
                Command().handle(programme='p', module=None, apply=True, read_files=True, all_programmes=False)
            aws.assert_not_called()
            index.assert_not_called()

    def test_missing_credentials_and_wrong_backend_fail_closed(self):
        with patch('boto3.Session') as session:
            session.return_value.get_credentials.return_value = None
            with self.assertRaisesMessage(CommandError, 'S3 credentials unavailable'):
                preflight()
            with override_settings(STORAGE_BACKEND='azure'), self.assertRaisesMessage(CommandError, 'require S3'):
                preflight()
