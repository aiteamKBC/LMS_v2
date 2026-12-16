import json
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase, RequestFactory
from django.middleware.csrf import get_token
from .reading_workspace_contract import identity, validate
from .reading_workspace import reading_workspace

VERSION = 'a' * 64
PAYLOAD = {'expectedRevision': 0, 'preferences': {'fontSize': 20, 'colourMode': 'cream', 'font': 'sans', 'focusParagraph': True},
           'notes': [{'id': 'n1', 'quote': 'Synthetic source.', 'note': 'A synthetic note.', 'colour': 'yellow'}]}


class ReadingContractTests(SimpleTestCase):
    def test_preserves_plain_note_content_without_executing_markup(self):
        payload = {**PAYLOAD, 'notes': [{**PAYLOAD['notes'][0], 'note': '<script>literal text</script>'}]}
        revision, preferences, notes = validate(payload)
        self.assertEqual(revision, 0)
        self.assertEqual(preferences['fontSize'], 20)
        self.assertEqual(notes[0]['note'], '<script>literal text</script>')

    def test_rejects_invalid_preference_domains_and_untrusted_owner_fields(self):
        for value in (-1, True, '20', float('nan'), float('inf'), 10000):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate({**PAYLOAD, 'preferences': {'fontSize': value}})
        with self.assertRaises(ValueError):
            validate({**PAYLOAD, 'ownerId': 19})

    def test_requires_bounded_unique_notes_and_explicit_revision(self):
        for payload in ({**PAYLOAD, 'expectedRevision': True}, {**PAYLOAD, 'notes': PAYLOAD['notes'] * 2},
                        {**PAYLOAD, 'notes': [{**PAYLOAD['notes'][0], 'note': 'x' * 6001}]},
                        {'preferences': {}, 'notes': []}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                validate(payload)

    def test_source_identity_is_explicit_and_versioned(self):
        self.assertEqual(identity('COMPONENT-A', VERSION), ('COMPONENT-A', VERSION))
        for component, version in (('', VERSION), ('x' * 101, VERSION), ('A', 'unknown'), ('A', None)):
            with self.assertRaises(ValueError):
                identity(component, version)


class ReadingEndpointTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.account = SimpleNamespace(pk=7, id=7, role='learner')

    def request(self, method='GET', query='', payload=None, csrf=True):
        path = f'/learner_api/reading/workspace/C1/?version={VERSION}{query}'
        request = self.factory.get(path) if method == 'GET' else self.factory.put(path, data=json.dumps(payload or PAYLOAD), content_type='application/json')
        if csrf:
            token = get_token(request)
            request.COOKIES['csrftoken'] = request.META['CSRF_COOKIE']
            request.META['HTTP_X_CSRFTOKEN'] = token
        request.login_account = self.account
        return request

    def snapshot(self):
        return {'preferences': {}, 'notes': [], 'revision': 0, 'previousVersions': []}

    def test_read_uses_authenticated_owner_and_never_another_client_identity(self):
        with patch('login.permissions.authenticate_request', return_value=self.account), patch('learner_api.reading_workspace.read', return_value=self.snapshot()) as read:
            response = reading_workspace(self.request(query='&ownerId=999'), 'C1')
        self.assertEqual(response.status_code, 200)
        read.assert_called_once_with(7, 'C1', VERSION)
        self.assertEqual(json.loads(response.content)['ownerId'], 7)
        self.assertIn('no-store', response['Cache-Control'])

    def test_two_accounts_get_their_own_scope(self):
        with patch('learner_api.reading_workspace.read', return_value=self.snapshot()) as read:
            for owner in (7, 8):
                self.account = SimpleNamespace(pk=owner, id=owner, role='learner')
                with patch('login.permissions.authenticate_request', return_value=self.account):
                    self.assertEqual(reading_workspace(self.request(), 'C1').status_code, 200)
            self.assertEqual([call.args[0] for call in read.call_args_list], [7, 8])

    def test_preview_and_unauthorised_roles_cannot_save(self):
        with patch('learner_api.reading_workspace.save') as save:
            with patch('login.permissions.authenticate_request', return_value=self.account):
                self.assertEqual(reading_workspace(self.request('PUT', '&preview=1'), 'C1').status_code, 403)
            with patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='employer')):
                self.assertEqual(reading_workspace(self.request('PUT'), 'C1').status_code, 403)
            with patch('login.permissions.authenticate_request', return_value=None):
                self.assertEqual(reading_workspace(self.request('PUT'), 'C1').status_code, 401)
            save.assert_not_called()

    def test_csrf_is_required_for_writes(self):
        with patch('login.permissions.authenticate_request', return_value=self.account), patch('learner_api.reading_workspace.save') as save:
            self.assertEqual(reading_workspace(self.request('PUT', csrf=False), 'C1').status_code, 403)
            save.assert_not_called()

    def test_valid_save_and_visible_concurrency_conflict(self):
        with patch('login.permissions.authenticate_request', return_value=self.account), patch('learner_api.reading_workspace.save', return_value={**self.snapshot(), 'revision': 1}) as save:
            self.assertEqual(reading_workspace(self.request('PUT'), 'C1').status_code, 200)
            self.assertEqual(save.call_args.args[:3], (7, 'C1', VERSION))
            save.return_value = None
            response = reading_workspace(self.request('PUT'), 'C1')
            self.assertEqual(response.status_code, 409)
            self.assertEqual(json.loads(response.content)['code'], 'revision_conflict')


class StudioPersonalPreviewTests(SimpleTestCase):
    def timing_request(self, mode, action, payload):
        from .personal_learning import learner_request
        identity = f'pl.7.{mode}.MOD-A'
        path = f'/learner_api/personal-learning/{identity}/request/?path=/learner_api/time-tracking/{action}/'
        request = RequestFactory().post(path, data=json.dumps(payload), content_type='application/json', HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        account = SimpleNamespace(id=7, pk=7, role='admin')
        detail = {'learningAccess': {'blocked': False}, 'components': [{'componentId': 'C1', 'type': 'reading'}]}
        with patch('learner_api.personal_learning.authenticate_request', return_value=account), patch('learner_api.personal_learning.course_detail', return_value=(detail, {})):
            return learner_request(request, identity)

    def test_preview_start_never_requests_a_durable_timing_draft(self):
        payload = {'activityId': 'C1', 'activityKind': 'component', 'countingMode': 'visible_page', 'persistent': True}
        with patch('learner_api.time_tracking.issue_tracking_session', return_value={}) as issue:
            for mode in ('preview', 'all', 'study'):
                self.assertEqual(self.timing_request(mode, 'start', payload).status_code, 200)
                self.assertEqual(issue.call_args.kwargs['persistent'], mode == 'study')

    def test_signed_preview_checkpoint_is_transient_and_owner_bound(self):
        from .time_tracking import issue_tracking_session
        session = issue_tracking_session(activity_kind='component', activity_id='C1', learner_kind='personal',
                                         learner_id='pl.7.preview.MOD-A', counting_mode='visible_page')
        payload = {'activityId': 'C1', 'activityKind': 'component', 'trackingToken': session['trackingToken'], 'elapsedSeconds': 37}
        with patch('learner_api.timing_drafts.checkpoint') as durable:
            response = self.timing_request('preview', 'checkpoint', payload)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(json.loads(response.content), {**session, 'savedSeconds': 37,
                'elapsedMilliseconds': json.loads(response.content)['elapsedMilliseconds'], 'persistent': False, 'preview': True})
            self.assertEqual(self.timing_request('all', 'checkpoint', payload).status_code, 400)
            durable.assert_not_called()

    def test_study_checkpoint_retains_the_existing_persistence_workflow(self):
        payload = {'activityId': 'C1', 'activityKind': 'component', 'trackingToken': 'signed-study', 'elapsedSeconds': 37}
        with patch('learner_api.timing_drafts.checkpoint', return_value={'persistent': True, 'savedSeconds': 37}) as durable:
            response = self.timing_request('study', 'checkpoint', payload)
        self.assertEqual(response.status_code, 200)
        durable.assert_called_once_with('signed-study', activity_kind='component', activity_id='C1',
                                       learner_kind='personal', learner_id='pl.7.study.MOD-A', seconds=37)

    def test_old_persistent_preview_token_cannot_resume_a_durable_draft(self):
        from django.core import signing
        from .time_tracking import TRACKING_SALT
        from django.utils import timezone
        claims = {'sessionId': 'old-preview', 'learnerKind': 'personal', 'learnerId': 'pl.7.preview.MOD-A',
                  'activityKind': 'component', 'activityId': 'C1', 'countingMode': 'visible_page',
                  'startedAt': timezone.now().isoformat(), 'persistent': True}
        payload = {'activityId': 'C1', 'activityKind': 'component', 'trackingToken': signing.dumps(claims, salt=TRACKING_SALT)}
        with patch('learner_api.timing_drafts.checkpoint') as durable:
            response = self.timing_request('preview', 'checkpoint', payload)
            self.assertEqual(response.status_code, 400)
            self.assertIn('Reopen this preview', json.loads(response.content)['error'])
            durable.assert_not_called()

    def test_point_projection_uses_only_the_owned_preview_module_and_visible_components(self):
        from .personal_learning import learner_request
        identity = 'pl.7.preview.MOD-A'
        request = RequestFactory().get(f'/learner_api/personal-learning/{identity}/request/',
                                      {'path': f'/learner_api/web-points/commercial/{identity}/'})
        account = SimpleNamespace(id=7, pk=7, role='admin')
        detail = {'components': [{'componentId': 'C1', 'weekId': 'W1', 'moduleId': 'MOD-A'},
                                 {'componentId': 'C2', 'weekId': 'W2', 'moduleId': 'OTHER'}]}
        configs = {'W1': {'moduleId': 'MOD-A', 'points': [{'id': 'P1', 'title': 'One idea', 'componentIds': ['C1', 'removed', 'C2']}]}}
        with patch('learner_api.personal_learning.authenticate_request', return_value=account), patch('learner_api.personal_learning.course_detail', return_value=(detail, {})), patch('curriculum_api.web_week_points.read_configurations', return_value=configs) as read:
            response = learner_request(request, identity)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['weeks']['W1']['points'][0]['componentIds'], ['C1'])
        read.assert_called_once_with({'W1'})

    def test_another_admin_cannot_open_the_preview_identity(self):
        from .personal_learning import learner_request
        request = RequestFactory().get('/learner_api/personal-learning/pl.7.preview.MOD-A/request/',
                                      {'path': '/learner_api/web-points/commercial/pl.7.preview.MOD-A/'})
        with patch('learner_api.personal_learning.authenticate_request', return_value=SimpleNamespace(id=8, pk=8, role='admin')), patch('learner_api.personal_learning.course_detail') as load:
            self.assertEqual(learner_request(request, 'pl.7.preview.MOD-A').status_code, 403)
            load.assert_not_called()
