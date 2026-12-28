"""Synthetic coursework only. Storage, LMS and provider are mocked."""
import io
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from .hub_assignments import UPLOAD, coursework, document_text, resource_path
from .hub_assessment import AssessmentUnavailable, input_fingerprint
from .hub_pilot import assignment_review, request_body, submit
from .test_hub_assessment import fixture


class AssignmentTests(TestCase):
    def setUp(self):
        # Library and storage remain offline, just like the meeting reader.
        for target, result in [('HubMaterial.objects.in_bulk', {}), ('lms', []), ('content_stamp', 'version-1')]:
            mock = patch('qms_api.hub_library.' + target, return_value=result)
            mock.start()
            self.addCleanup(mock.stop)
        self.booking = dict(booking='1', learner_key='2', graph_event_id='event', owner='owner',
                            event_type='mcr', scheduled_date='2026-12-10', enrolment_id=3,
                            programme_id='p', full_name='Test Learner', owner_name='Test Coach')
        self.row = dict(id='one', lms=self.booking, begins='2026-12-10T11:00Z',
                        kind='MCM', ended=True, block='', sourceVersion='v')
        topic = dict(id='2', question='Build a forecast', resources=[
            dict(fileName='Assignment Brief.pdf', url=UPLOAD+'m/c/brief.pdf'),
            dict(fileName='Model_Answer.pdf', url=UPLOAD+'m/c/solution.pdf')])
        cfg = dict(assignmentTopics=json.dumps([dict(id='1', question='Other topic'), topic]))
        self.rec = dict(submission='private-id', submitted_at='2026-12-09', component='c', module='m',
                        programme='p', week='w',
                        topic='2', config=json.dumps(cfg), outcomes=['Measure variation'], has_file=True,
                        question='', answer='Test Learner used data from https://example.org/private')

    def test_exact_topic_and_reference_only_transport(self):
        with patch('qms_api.hub_assignments.lms', return_value=[self.rec]) as query, patch(
                'qms_api.hub_assignments.document_text', side_effect=['Work', 'Task', 'Model answer: Reference']) as read:
            work = coursework(self.row, read_files=True)
        self.assertEqual(query.call_args.args[1], [self.row['begins'], '1', '2', 'event', 'owner',
                                                  'mcr', '2026-12-10', 3, 'p'])
        self.assertEqual(read.call_count, 3)
        form, ctx, _ = fixture('MCM')
        form.update(sourceText='Form', additionalEvidenceInstructions='Instructions')
        ctx['model'] = 'gpt-5.4-mini'
        ctx['evidence'][0]['id'] = 'C1'
        ctx['deterministicResults']['test-0'].update(evidenceIds=['C1'], limitations=[])
        before = input_fingerprint(form, ctx)
        ctx['coursework'] = work
        self.assertNotEqual(before, input_fingerprint(form, ctx))
        body = request_body(form, ctx, self.booking)
        payload = json.loads(body['messages'][1]['content'])
        self.assertEqual([cue[0] for cue in payload['cues']], ['C1'])
        refs = payload['coursework'][0]['materials']
        self.assertIn(dict(kind='modelSolution', text='Model answer: Reference'), refs)
        self.assertIn(dict(kind='submittedFile', text='Work'), refs)
        self.assertIn(dict(kind='learningOutcome', text='Measure variation'), refs)
        self.assertIn(dict(kind='brief', text='Task'), refs)
        for private in ('Test Learner', 'https:', 'Other topic', 'private-id', 'solution.pdf', work[0]['source']):
            self.assertNotIn(private, json.dumps(body))

    def test_no_join_by_date_or_neighbouring_topic(self):
        with patch('qms_api.hub_assignments.lms') as query:
            for change in [dict(kind='PR'), dict(block='Missed'), dict(ended=False), dict(lms=None)]:
                self.assertEqual(coursework(dict(self.row, **change), read_files=True), [])
            query.assert_not_called()
            query.return_value = [dict(self.rec, topic='3'), dict(self.rec, config=None, topic='1')]
            self.assertEqual(coursework(self.row, read_files=True), [])

    def test_unreadable_files_and_metadata_only(self):
        with patch('qms_api.hub_assignments.lms', return_value=[self.rec]), patch(
                'qms_api.hub_assignments.document_text', side_effect=OSError) as read:
            preview = coursework(self.row, read_files=False)
            read.assert_not_called()
            self.assertEqual(preview, coursework(self.row, read_files=True))
        self.assertEqual(preview[0]['unavailable'], ['submittedFile', 'brief', 'modelSolution'])

    def test_filename_alone_does_not_establish_solution(self):
        with patch('qms_api.hub_assignments.lms', return_value=[self.rec]), patch(
                'qms_api.hub_assignments.document_text', side_effect=['Work', 'Task', 'Unrelated contents']):
            item = coursework(self.row, read_files=True)[0]
        self.assertEqual(item['unavailable'], ['modelSolution'])
        self.assertNotIn('Unrelated contents', json.dumps(item))

    def test_dry_run_never_reserves_a_slot_or_calls_provider(self):
        _, ctx, _ = fixture('MCM')
        ctx.update(coursework=[dict(materials=[dict(kind='submission', text='Private text')],
                                    unavailable=['brief'])])
        with patch('qms_api.hub_pilot.inventory', return_value=iter([self.row])), patch(
                'qms_api.hub_pilot.verified_context', return_value=ctx) as prepare, patch(
                'qms_api.hub_pilot.request_body'), patch('qms_api.hub_pilot.submit') as send:
            message = assignment_review('one')
        prepare.assert_called_once_with(self.row, read_files=False, index=False)
        self.assertIn('No request sent', message)
        self.assertNotIn('Private text', message)
        send.assert_not_called()

    def test_explicit_text_only_rechecks_scope_without_opening_files(self):
        row = dict(self.row, uniqueMeeting=True)
        group = dict(source='ref', materials=[dict(kind='submission', text='Work'),
                                              dict(kind='brief', text='Task')], unavailable=['modelSolution'])
        cue = dict(id='F1', text='Response')
        ctx = dict(sessionId='one', sourceVersion='v', filesChecked=False, coursework=[group],
                   programme={'ksbs': []}, evidence=[cue, dict(id='C1', text='Verified speech')])
        with patch('qms_api.hub_pilot.inventory', side_effect=lambda _: iter([row])), patch(
                'qms_api.hub_pilot.verified_context', return_value=ctx) as prepare, patch(
                'qms_api.hub_pilot.satisfaction_cue', return_value=cue), patch(
                'qms_api.hub_pilot.coursework', return_value=[group]) as check, patch(
                'qms_api.hub_pilot.request_body', return_value={}), patch(
                'qms_api.hub_pilot.input_fingerprint', return_value='key'), patch(
                'qms_api.hub_pilot.checked_response', return_value={}), patch(
                'qms_api.hub_pilot.HubAnalysis.objects') as jobs, patch('openai.OpenAI') as provider:
            jobs.filter.return_value.exists.return_value = False
            jobs.create.return_value.error_code = ''
            choice = SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content='{}'))
            call = provider.return_value.chat.completions.create
            call.return_value = SimpleNamespace(choices=[choice], model='test')
            self.assertEqual(assignment_review('one', send=True, text_only=True).strip(), 'completed')
            prepare.assert_called_once_with(row, read_files=False, index=False)
            check.assert_called_once_with(row, read_files=False, index=False, catalogue=[], transcript='Verified speech')
            saved = jobs.create.return_value.result
            self.assertTrue(saved['textOnly'])
            self.assertEqual(saved['coursework'][0]['unavailable'], ['modelSolution'])
            check.return_value = []
            with self.assertRaises(AssessmentUnavailable):
                assignment_review('one', send=True, text_only=True)
            ctx['evidence'] = []
            with self.assertRaises(AssessmentUnavailable):
                assignment_review('one', send=True, text_only=True)
            with self.assertRaises(AssessmentUnavailable):
                assignment_review('one', send=True, text_only=True, read_files=True)
            call.assert_called_once()
            jobs.filter.return_value.exists.return_value = True
            self.assertEqual(assignment_review('one', send=True, text_only=True), 'duplicate prevented')

    def test_completed_job_records_provenance_without_copying_documents(self):
        group = dict(source='fingerprint', unavailable=[],
                     materials=[dict(kind='submission', text='Private text')])
        ctx = dict(sessionId='one', sourceVersion='v', model='test', filesChecked=True, coursework=[group],
                   programme={'ksbs': []}, evidence=[])
        with patch('qms_api.hub_pilot.inventory', return_value=iter([self.row])), patch(
                'qms_api.hub_pilot.coursework', return_value=[group]), patch(
                'qms_api.hub_pilot.HubAnalysis.objects') as jobs, patch('openai.OpenAI') as provider:
            jobs.create.return_value.error_code = ''
            choice = SimpleNamespace(finish_reason='stop', message=SimpleNamespace(content='{}'))
            provider.return_value.chat.completions.create.return_value = SimpleNamespace(choices=[choice], model='test')
            submit('slot', {'version':'v'}, ctx, {}, 'v', 'key', lambda data: data)
            result = jobs.create.return_value.result
        self.assertEqual(result['coursework'], [dict(source='fingerprint', unavailable=[], included=['submission'],
                                                    references=[])])
        self.assertNotIn('Private text', json.dumps(result))

    def test_office_file_from_owned_storage_is_extracted_in_memory(self):
        from docx import Document
        doc = Document()
        doc.add_paragraph('Model solution for topic two')
        stream = io.BytesIO()
        doc.save(stream)
        data = stream.getvalue()
        with patch('curriculum_api.upload_storage.open_stream', return_value=([data], len(data), '')):
            self.assertEqual(document_text({}, 'test.docx'), 'Model solution for topic two')

    def test_unsafe_or_unrelated_uploads_are_not_read(self):
        for url in ('https://example.org/file.pdf', UPLOAD+'other/c/doc.pdf', UPLOAD+'m/other/doc.pdf',
                    UPLOAD+'m/c/%2e%2e%2fdoc.pdf', UPLOAD+'m/c/a%5Cb.pdf'):
            self.assertIsNone(resource_path(self.rec, {'url':url}))
        with patch('learner_api.evidence_storage.download_blob_bytes') as read:
            self.assertFalse(document_text({'original_filename': None}))
            read.assert_not_called()

    def test_bounded_storage_read(self):
        with patch('curriculum_api.upload_storage.open_stream', return_value=([b'Sample'], 6, 'text/plain')):
            self.assertEqual(document_text({}, 'test.txt'), 'Sample')
        with patch('learner_api.evidence_storage.download_blob_bytes', return_value=b'Work') as read:
            record = dict(original_filename='work.txt', size_bytes=4, container='test',
                          blob_name='owned', content_type='text/plain')
            self.assertEqual(document_text(record), 'Work')
            self.assertIn('max_bytes', read.call_args.kwargs)

    def test_changed_submission_or_preview_cannot_send(self):
        with patch('qms_api.hub_pilot.inventory', side_effect=lambda _: iter([self.row])), patch(
                'qms_api.hub_pilot.coursework', return_value=[]), patch('qms_api.hub_pilot.HubAnalysis.objects') as jobs:
            for checked, missing in [(True, []), (False, []), (True, ['modelSolution'])]:
                ctx = dict(sessionId='one', sourceVersion='v', filesChecked=checked, coursework=[dict(unavailable=missing)],
                           programme={'ksbs': []}, evidence=[dict(id='C1', text='Speech')])
                with self.assertRaises(AssessmentUnavailable):
                    submit('slot', {}, ctx, {}, 'v', 'fingerprint', None)
            jobs.create.assert_not_called()
            jobs.filter.return_value.exists.return_value = True
            self.assertEqual(assignment_review('one', send=True), 'duplicate prevented')

    def test_hybrid_context_is_private_scoped_and_rejects_unmatched_passages(self):
        lesson = dict(programme='p', module='m', week='w', type='reading',
                      component='reading', config={'readingContent':'Annual expenditure'})
        other = dict(lesson, component='other', config={'readingContent':'Recipe book'})
        with patch('qms_api.hub_assignments.lms', return_value=[self.rec]), patch(
                'qms_api.hub_library.lms', return_value=[lesson, other]), patch(
                'qms_api.hub_assignments.document_text') as read:
            groups = coursework(self.row, read_files=False, transcript='Private speech about recipe book',
                                catalogue=[dict(code='K1', description='Forecast expenditure')])
        read.assert_not_called()
        materials = groups[0]['materials']
        self.assertEqual([m['text'] for m in materials if m['kind']=='reading'], ['Annual expenditure'])
        self.assertEqual(materials[-1]['via'], ['concept'])
        self.assertNotIn('Private speech', json.dumps(groups))
        self.assertNotIn('Recipe book', json.dumps(groups))
