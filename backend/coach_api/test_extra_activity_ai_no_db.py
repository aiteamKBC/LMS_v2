"""Native Extra Activity AI routes: real authorization, private SQLite, mocked AI/storage."""
import json
import sqlite3
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.middleware.csrf import get_token
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve

from . import ai_marking, extra_activity_ai


@override_settings(OPENAI_API_KEY='synthetic-not-a-key', OPENAI_MODEL='offline-model')
class ExtraActivityAiTests(SimpleTestCase):
    activity = '00000000-0000-0000-0000-000000000001'

    def setUp(self):
        self.factory = RequestFactory(enforce_csrf_checks=True)
        self.account = SimpleNamespace(subject_type='staff', subject_id=3, role='staff')
        self.staff = SimpleNamespace(id=3, username='Example Coach', email='coach@example.invalid', access='coach')
        self.auth = self.enterContext(patch('login.permissions.authenticate_request', side_effect=self.authenticate))
        self.grants = self.enterContext(patch('login.permissions._accesses_of', return_value={'coach'}))
        staff_manager = self.enterContext(patch('coach_api.auth.staff_actor'))
        staff_manager.return_value = self.staff
        self.enterContext(patch('coach_api.auth._staff_access', side_effect=lambda staff: staff.access))
        self.refresh = self.enterContext(patch('coach_api.dashboard_refresh.schedule_coach_dashboard_refresh'))
        self.invalidate = self.enterContext(patch('coach_api.dashboard_cache.invalidate_coach_dashboard_cache'))
        self.enterContext(patch('coach_api.extra_activities._coach_email_sql', return_value='l.coach_email'))

        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.create_function('btrim', 1, lambda value: str(value or '').strip())
        self.db.executescript('''ATTACH DATABASE ':memory:' AS Learner;
            ATTACH DATABASE ':memory:' AS curriculum;
            CREATE TABLE curriculum.programmes(programme_id, name);
            INSERT INTO curriculum.programmes VALUES('P1','Example Programme');
            CREATE TABLE Learner.learners(id, enrolment_id, learner_type, full_name, programme_id, coach_email);
            INSERT INTO Learner.learners VALUES(70,7,'apprenticeship','Example Learner','P1','coach@example.invalid');
            CREATE TABLE Learner.extra_activities(id,learner_id,learner_kind,status,title,requested_minutes,
                reflection_payload,review_note,reviewed_by,reviewed_at,submitted_at);
            CREATE TABLE Learner.evidence_files(id,learner_profile_id,learner_kind,section_ref,status,
                blob_name,original_filename,content_type,size_bytes,uploaded_at);
        ''')
        payload = {'assignmentAnswer': 'I compared two delivery methods.', 'whatYouLearned': 'I learned how to measure delays.',
                   'learnerId': '999', 'learnerKind': 'commercial', 'activityId': 'foreign', 'activityType': 'video',
                   'monthlySections': {'assignment': 'FORGED OVERRIDE'},
                   'monthlyAssignment': {'understood': 'Why the baseline matters.', 'gainedSkills': 'Measuring results.',
                       'claims': [{'code': 'K5', 'explanation': 'I used this knowledge.'}],
                       'evidence': [{'id': 'other', 'name': 'A submitted reference'}]},
                   'actualTimeHours': '999'}
        self.db.execute('INSERT INTO Learner.extra_activities VALUES(?,?,?,?,?,?,?,?,?,?,?)',
            [self.activity,70,'apprenticeship','pending','Extra learning',120,json.dumps({'full_submission': payload}),
             'Existing saved feedback','Previous Coach',None,None])
        for identity, profile, kind, section, status in (
            ('own',70,'apprenticeship',f'extra:{self.activity}','approved'),
            ('other',70,'apprenticeship','extra:another-activity','approved'),
            ('pending',70,'apprenticeship',f'extra:{self.activity}','pending'),
            ('rejected',70,'apprenticeship',f'extra:{self.activity}','rejected'),
            ('foreign',90,'apprenticeship',f'extra:{self.activity}','approved'),
            ('wrong-kind',70,'commercial',f'extra:{self.activity}','approved'),
        ):
            self.db.execute('INSERT INTO Learner.evidence_files VALUES(?,?,?,?,?,?,?,?,?,?)',
                [identity,profile,kind,section,status,identity,f'{identity}.txt','text/plain',100,1])
        self.sql = []
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor

        def execute(sql, params):
            self.assertTrue(sql.lstrip().upper().startswith('SELECT'), 'AI endpoints must never write')
            self.sql.append((sql, params))
            result = self.db.execute(sql.replace('%s','?'), [str(v) if type(v).__name__ == 'UUID' else v for v in params])
            cursor.description = result.description
            cursor.fetchone.side_effect = result.fetchone
            cursor.fetchall.side_effect = result.fetchall

        cursor.execute.side_effect = execute
        connection = MagicMock()
        connection.cursor.return_value = cursor
        for module in (extra_activity_ai, ai_marking):
            self.enterContext(patch.object(module, 'connections', {'enrolment': connection}))
        self.storage = self.enterContext(patch('learner_api.evidence_storage.download_blob_bytes', return_value=b'APPROVED FILE CONTENT'))
        self.component = self.enterContext(patch.object(ai_marking, 'load_component_ksbs'))
        self.enterContext(patch.object(ai_marking, 'load_epa_plan', return_value=('', '')))
        self.enterContext(patch.object(ai_marking, 'load_prompt_document', return_value='ORIGINAL POLICY'))
        self.client = self.enterContext(patch.object(ai_marking, '_openai_client'))
        self.generate = self.client.return_value.chat.completions.create
        self.generate.return_value.choices = [SimpleNamespace(message=SimpleNamespace(content='Synthetic draft for coach review'))]

    def authenticate(self, request):
        request.login_account = self.account
        return self.account

    def request(self, action='ai-feedback', *, method=None, data=None, csrf=True, query=''):
        method = method or ('GET' if action == 'ai-prompt' else 'POST')
        path = f'/coach_api/coach/extra-activities/{self.activity}/{action}'
        if isinstance(data, dict):
            request = self.factory.post(path + query, data)
        else:
            request = self.factory.generic(method, path + query, data or b'', content_type='application/json')
        if csrf:
            request.META['HTTP_X_CSRFTOKEN'] = get_token(request)
            request.COOKIES['csrftoken'] = request.META['CSRF_COOKIE']
        route = resolve(path)
        return route.func(request, **route.kwargs)

    def test_prompt_is_read_only_and_matches_the_assignment_policy(self):
        response = self.request('ai-prompt')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['prompt'], 'ORIGINAL POLICY')
        self.assertEqual(json.loads(response.content)['kind'], 'assignment')
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertEqual(len(self.sql), 1)
        self.generate.assert_not_called()
        self.storage.assert_not_called()

    def test_native_answers_and_only_owned_approved_activity_files_reach_the_model(self):
        before = self.db.total_changes
        response = self.request()
        self.assertEqual(response.status_code, 200)
        result = json.loads(response.content)
        self.assertEqual(result['feedback'], 'Synthetic draft for coach review')
        self.assertEqual([f['filename'] for f in result['meta']['evidenceFiles']], ['own.txt'])
        messages = self.generate.call_args.kwargs['messages']
        for expected in ('I compared two delivery methods.', 'I learned how to measure delays.',
                         'Why the baseline matters.', 'Measuring results.', 'K5', 'APPROVED FILE CONTENT', 'Example Learner'):
            self.assertIn(expected, messages[1]['content'])
        self.assertNotIn('FORGED OVERRIDE', messages[1]['content'])
        self.assertIn('Learner claimed 2', messages[1]['content'])
        self.assertIn('do not award KSBs', messages[0]['content'])
        self.component.assert_not_called()
        self.assertEqual(self.db.total_changes, before)
        self.assertEqual(self.db.execute('SELECT status,review_note FROM Learner.extra_activities').fetchone(),
                         ('pending','Existing saved feedback'))
        self.refresh.assert_not_called()
        self.invalidate.assert_not_called()
        self.assertEqual(len(self.sql), 3)  # one activity, one identity bridge, its files

    def test_commercial_identity_and_completed_or_returned_records_remain_read_only(self):
        self.db.execute("UPDATE Learner.learners SET learner_type='commercial'")
        self.db.execute("UPDATE Learner.extra_activities SET learner_kind='commercial'")
        for status in ('approved', 'returned', 'pending'):
            with self.subTest(status=status):
                self.db.execute('UPDATE Learner.extra_activities SET status=?', [status])
                before = self.db.total_changes
                self.assertEqual(self.request().status_code, 200)
                self.assertEqual(self.db.total_changes, before)

    def test_missing_draft_other_coach_and_mismatched_learner_kind_are_hidden(self):
        for change in ("UPDATE Learner.extra_activities SET status='draft'",
                       "UPDATE Learner.extra_activities SET status='pending'; UPDATE Learner.learners SET coach_email='another@example.invalid'",
                       "UPDATE Learner.learners SET coach_email='coach@example.invalid',learner_type='commercial'",
                       'DELETE FROM Learner.extra_activities'):
            self.db.executescript(change)
            for action in ('ai-prompt', 'ai-feedback'):
                self.assertEqual(self.request(action).status_code, 404)
        self.generate.assert_not_called()
        self.storage.assert_not_called()

    def test_unauthenticated_and_unpermitted_roles_never_read_the_activity(self):
        self.auth.return_value = None
        self.auth.side_effect = None
        self.assertEqual(self.request().status_code, 401)
        self.auth.side_effect = self.authenticate
        for role, grants in (('learner', {'coach'}), ('staff', {'tutor'})):
            self.account.role = role
            self.grants.return_value = grants
            self.assertEqual(self.request().status_code, 403)
        self.assertEqual(self.sql, [])
        self.generate.assert_not_called()

    def test_csrf_and_spoofed_owner_are_refused_before_data_or_model_access(self):
        self.assertEqual(self.request(csrf=False).status_code, 403)
        self.assertEqual(self.request(query='?ownerEmail=another@example.invalid').status_code, 403)
        self.assertEqual(self.request(query='?viewAsCoach=another@example.invalid').status_code, 403)
        self.assertEqual(self.sql, [])

    def test_super_admin_view_as_drafts_without_writes_or_refresh(self):
        selected = SimpleNamespace(id=4, username='Selected Coach', email=self.staff.email, access='coach')
        self.staff.access = 'super-admin'
        self.grants.return_value = {'super-admin'}
        with patch('coach_api.auth._find_coach_staff', return_value=selected):
            self.assertEqual(self.request(query='?viewAsCoach=coach@example.invalid').status_code, 200)
        self.refresh.assert_not_called()
        self.invalidate.assert_not_called()

    def test_method_limits_are_preserved(self):
        self.assertEqual(self.request(method='GET').status_code, 405)
        self.assertEqual(self.request('ai-prompt', method='POST').status_code, 405)
        self.assertEqual(self.sql, [])

    def test_custom_prompt_and_upload_apply_only_to_this_draft(self):
        guide = SimpleUploadedFile('criteria.txt', b'EXTRA CRITERIA', content_type='text/plain')
        response = self.request(data={'prompt': 'EDITED POLICY', 'promptFile': guide})
        self.assertEqual(response.status_code, 200)
        system = self.generate.call_args.kwargs['messages'][0]['content']
        self.assertIn('EDITED POLICY', system)
        self.assertIn('EXTRA CRITERIA', system)
        self.assertEqual(json.loads(response.content)['meta']['promptSource'], 'custom-file')
        self.assertEqual(json.loads(self.request('ai-prompt').content)['prompt'], 'ORIGINAL POLICY')

    def test_blank_prompt_uses_saved_policy_and_invalid_inputs_never_generate(self):
        self.assertEqual(self.request(data=b'{"prompt":""}').status_code, 200)
        self.assertTrue(self.generate.call_args.kwargs['messages'][0]['content'].startswith('ORIGINAL POLICY'))
        self.generate.reset_mock()
        for body in (b'{', json.dumps({'prompt': 'x' * (ai_marking.MAX_PROMPT_CHARS + 1)}).encode()):
            self.assertEqual(self.request(data=body).status_code, 400)
        guide = SimpleUploadedFile('bad.exe', b'invalid', content_type='application/octet-stream')
        self.assertEqual(self.request(data={'promptFile': guide}).status_code, 400)
        self.generate.assert_not_called()

    def test_config_and_model_failures_leave_saved_feedback_and_status_intact(self):
        before = self.db.total_changes
        with override_settings(OPENAI_API_KEY=''):
            self.assertEqual(self.request().status_code, 503)
        self.generate.assert_not_called()
        self.generate.return_value.choices = []
        self.assertEqual(self.request().status_code, 502)
        self.assertEqual(self.db.total_changes, before)

    def test_legacy_ai_entry_points_keep_their_original_loader_and_contract(self):
        item = extra_activity_ai._submission(self.activity, self.staff.email)
        with patch.object(ai_marking, '_load_scoped_submission', return_value=(item, None)) as loader:
            get = self.factory.get('/legacy/')
            self.assertEqual(unwrap(ai_marking.coach_marking_ai_prompt)(get, self.activity).status_code, 200)
            post = self.factory.post('/legacy/', '{}', content_type='application/json')
            self.assertEqual(unwrap(ai_marking.coach_marking_ai_feedback)(post, self.activity).status_code, 200)
            self.assertEqual(loader.call_count, 2)
