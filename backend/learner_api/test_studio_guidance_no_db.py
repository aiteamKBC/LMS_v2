"""Guidance payload, assignment boundaries and access; no DB/network."""
import json
import os
from types import SimpleNamespace
from unittest.mock import patch
from django.db import DatabaseError
from django.test import SimpleTestCase, RequestFactory, override_settings
from django.urls import resolve, reverse
from old_otjh.service import ServiceError
from . import studio_guidance as guidance


@override_settings(ROOT_URLCONF='config.urls')
class StudioGuidanceTests(SimpleTestCase):
    def setUp(self):
        self.assigned = self.enterContext(patch("learner_api.studio_scope.assigned_component_ids", return_value=["G", "R"]))
        self.enterContext(patch.dict(os.environ, {'LEARNER_API_REQUIRE_AUTH': '1'}))
        self.owner = self.enterContext(patch.object(guidance.canonical_learning, 'require_profile',
            return_value={'id': 70, 'enrolment_id': 7, 'learner_type': 'commercial'}))
        self.query = self.enterContext(patch.object(guidance.canonical_learning, 'query', return_value=[
            {'id': 'G', 'type': 'reading', 'title': 'Instructions', 'description': 'Authored fallback',
             'settings': {'legacySettings': json.dumps({'navigationOnly': True}), 'readingContent': '<p>Useful instructions</p>',
                          'componentFiles': [{'url': 'https://example.test/extra.pdf', 'fileName': 'Appendix'}],
                          'quizAnswers': ['PRIVATE'], 'irrelevantContent': 'DO NOT SEND'}},
            {'id': 'R', 'type': 'reading', 'title': 'Optional reading', 'description': None,
             'settings': {'navigationOnly': False, 'optional': True, 'resourceUrl': 'https://example.test/read.pdf'}},
        ]))

    def test_small_payload_contains_only_requested_guidance_and_assigned_resource_urls(self):
        for kind in ('commercial', 'apprenticeship'):
            self.owner.return_value['learner_type'] = kind
            result = guidance.read_guidance(kind, 7, 'M', 'W', ['G'])
            self.assertEqual(set(result), {'id', 'moduleId', 'weekId', 'components', 'resourceUrls'})
            self.assertEqual(result['resourceUrls'], ['https://example.test/read.pdf'])
            self.assertEqual(result['components'][0]['contentHtml'], '<p>Useful instructions</p>')
            self.assertEqual(result['components'][0]['files'][0]['fileName'], 'Appendix')
            self.assertEqual(result['components'][0]['description'], 'Authored fallback')
            self.assertNotIn('PRIVATE', json.dumps(result))
            self.assertNotIn('DO NOT SEND', json.dumps(result))
            self.assertLess(len(json.dumps(result)), 800)
        self.assertEqual(self.query.call_args.args[1], [['G'], ['G'], 'M', 'W', ['G', 'R']])

    def test_optional_readings_missing_guides_and_non_boolean_flags_are_never_guidance(self):
        for ids in (['R'], ['MISSING'], ['G', 'MISSING']):
            with self.subTest(ids=ids), self.assertRaises(ServiceError):
                guidance.read_guidance('commercial', 7, 'M', 'W', ids)
        self.query.return_value[0]['settings']['legacySettings'] = {'navigationOnly': 'true'}
        with self.assertRaises(ServiceError):
            guidance.read_guidance('commercial', 7, 'M', 'W', ['G'])

    def test_wrong_kind_and_unknown_owner_fail_before_content_reads(self):
        with self.assertRaises(ServiceError):
            guidance.read_guidance('apprenticeship', 7, 'M', 'W', ['G'])
        self.query.assert_not_called()

    def test_deployed_path_resolves_to_existing_guidance_view(self):
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                path = f'/learner_api/studio/{kind}/101/guidance/'
                match = resolve(path)
                self.assertIs(match.func, guidance.studio_guidance)
                self.assertEqual(match.url_name, 'learner-studio-guidance')
                self.assertEqual(match.kwargs, {'kind': kind, 'pk': 101})
                self.assertEqual(reverse('learner-studio-guidance', kwargs=match.kwargs), path)

    def request(self, account, method='get', query='moduleId=M&weekId=W&componentId=G', kind='commercial'):
        request = getattr(RequestFactory(), method)(f'/learner_api/studio/{kind}/7/guidance/?' + query)
        request.login_account = account
        match = resolve(request.path_info)
        with patch('login.permissions.authenticate_request', side_effect=lambda req: (setattr(req, 'login_account', account), account)[1]):
            return match.func(request, *match.args, **match.kwargs)

    def test_own_learner_and_staff_access_and_foreign_learner_denial(self):
        for role in ('learner', 'staff', 'admin'):
            response = self.request(SimpleNamespace(role=role, subject_id=7))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.query.reset_mock()
        self.assertEqual(self.request(SimpleNamespace(role='learner', subject_id=8)).status_code, 404)
        self.query.assert_not_called()

    def test_resolved_view_returns_frontend_contract_for_both_learner_types(self):
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                self.owner.return_value['learner_type'] = kind
                response = self.request(SimpleNamespace(role='learner', subject_id=7), kind=kind)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['Content-Type'], 'application/json')
                data = json.loads(response.content)
                self.assertEqual((data['id'], data['moduleId'], data['weekId']), ('7', 'M', 'W'))
                self.assertEqual(len(data['components']), 1)
                component = data['components'][0]
                self.assertEqual((component['componentId'], component['moduleId'], component['weekId']),
                                 ('G', 'M', 'W'))
                self.assertEqual(component['contentHtml'], '<p>Useful instructions</p>')
                self.assertEqual(data['resourceUrls'], ['https://example.test/read.pdf'])

    def test_anonymous_and_unprivileged_accounts_cannot_read_guidance(self):
        for account, status in ((None, 401), (SimpleNamespace(role='employer', subject_id=7), 403)):
            with self.subTest(status=status):
                response = self.request(account)
                self.assertEqual(response.status_code, status)
                self.assertEqual(response['Content-Type'], 'application/json')
                self.assertNotIn('components', json.loads(response.content))
        self.owner.assert_not_called()
        self.query.assert_not_called()

    def test_unassigned_guidance_and_empty_owned_scope_return_json_404(self):
        account = SimpleNamespace(role='learner', subject_id=7)
        response = self.request(account, query='moduleId=M&weekId=W&componentId=UNASSIGNED')
        self.assertEqual(response.status_code, 404)
        self.assertNotIn('components', json.loads(response.content))
        # An ownership-filtered query returning no rows must fail closed. This
        # checks the response contract, not PostgreSQL's ownership filtering.
        self.query.return_value = []
        for module, week in (('OTHER', 'W'), ('M', 'OTHER')):
            with self.subTest(module=module, week=week):
                response = self.request(account, query=f'moduleId={module}&weekId={week}&componentId=G')
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response['Content-Type'], 'application/json')
                self.assertNotIn('components', json.loads(response.content))
                self.assertEqual(self.query.call_args.args[1], [['G'], ['G'], module, week, ['G', 'R']])

    def test_invalid_scope_post_and_database_failures_never_fabricate_content(self):
        account = SimpleNamespace(role='learner', subject_id=7)
        self.assertEqual(self.request(account, method='post').status_code, 405)
        for query in ('', 'moduleId=M&weekId=W', 'moduleId=M&weekId=W&componentId=',
                      'moduleId=M&weekId=W&' + '&'.join('componentId=G' for _ in range(21))):
            self.assertEqual(self.request(account, query=query).status_code, 400)
        self.query.assert_not_called()
        self.query.side_effect = DatabaseError('offline')
        response = self.request(account)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('components', json.loads(response.content))
