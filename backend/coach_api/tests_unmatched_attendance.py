"""Isolated coach boundaries and durable email delivery (synthetic data only)."""
import json
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from inspect import unwrap
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from io import StringIO

from django.db import connections, IntegrityError, transaction
from django.test import RequestFactory
from django.http import JsonResponse
from django.core.management.base import CommandError
from . import unmatched_attendance as api, unmatched_notifications as mail
from .models import UnmatchedAttendanceNotice as Notice, UnmatchedAttendanceSettings as Settings

NOW = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
OWNER = 'coach@example.test'


def session():
    return dict(id='O1', seriesId='S1', sessionNumber=1, title='Example module', moduleId='M1', state='completed',
        startsAt=(NOW-timedelta(hours=3)).isoformat(), endsAt=(NOW-timedelta(hours=1)).isoformat(), reportReady=True,
        unmatchedAttendance=[dict(name='<Guest>', email='guest@example.test', seconds=3600, sourceRecordIds=['R1'], suggestedLearnerProfileId=2)],
        attendanceCandidates=[dict(learnerProfileId=1, name='Own learner', email='own@example.test'),
                              dict(learnerProfileId=2, name='Other learner', email='other@example.test')])


class CoachScopeTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def authorized(self, request, *, role='staff', access='coach', view_as=False, owner=OWNER):
        stack = ExitStack()
        self.addCleanup(stack.close)
        account = SimpleNamespace(subject_type='staff' if role == 'staff' else 'learner', subject_id=3, role=role)
        request.login_account = account
        request._dont_enforce_csrf_checks = True
        staff = SimpleNamespace(id=3, email=owner, access=access, username='Coach')
        stack.enter_context(patch('login.permissions.authenticate_request', return_value=account))
        stack.enter_context(patch('login.permissions._accesses_of', return_value={access}))
        manager = stack.enter_context(patch('coach_api.auth.StaffUser.objects'))
        manager.filter.return_value.only.return_value.first.return_value = staff
        stack.enter_context(patch('coach_api.auth._staff_access', return_value=access))
        if view_as:
            stack.enter_context(patch('coach_api.auth._find_coach_staff', return_value=staff))
        stack.enter_context(patch('coach_api.auth._invalidate_dashboard_after_mutation', side_effect=lambda view, req, response, identity: response))
        return request

    def test_projection_never_exposes_other_learners_or_suggestions(self):
        payload = api.review_payload(session(), 'M1', {1})
        self.assertEqual([c['learnerProfileId'] for c in payload['candidates']], [1])
        self.assertIsNone(payload['participants'][0]['suggestedLearnerProfileId'])
        self.assertNotIn('attendance', payload)
        self.assertNotIn('linkedIdentities', payload)
        self.assertIsNone(api.review_payload(session(), 'M1', {99}))

    @patch.object(api, 'coach_modules', return_value={'M1': {1}})
    @patch.object(api, 'saved_session', side_effect=lambda *args: session())
    def test_authenticated_coach_only_sees_own_choices(self, saved, modules):
        req = self.authorized(self.factory.get('/coach_api/coach/attendance/unmatched',
            {'seriesId': 'S1', 'moduleId': 'M1', 'sessionNumber': 1}))
        response = api.inbox(req)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(json.loads(response.content)['session']['candidates']), 1)
        modules.assert_called_once_with(OWNER)

    @patch.object(api, 'coach_modules', return_value={})
    @patch.object(api, 'saved_session')
    def test_unowned_session_is_not_read(self, saved, modules):
        req = self.authorized(self.factory.get('/', {'seriesId': 'S1', 'moduleId': 'M2', 'sessionNumber': 1}))
        self.assertEqual(api.inbox(req).status_code, 404)
        saved.assert_not_called()

    @patch.object(api, 'coach_modules')
    @patch.object(api, 'saved_session', side_effect=lambda *args: session())
    def test_shared_session_keeps_participants_but_separates_each_coachs_choices(self, saved, modules):
        scopes = {OWNER: {'M1': {1}}, 'second@example.test': {'M1': {2}}}
        modules.side_effect = scopes.__getitem__
        payloads = []
        for owner, expected_id in ((OWNER, 1), ('second@example.test', 2)):
            req = self.authorized(self.factory.get('/',
                {'seriesId': 'S1', 'moduleId': 'M1', 'sessionNumber': 1}), owner=owner)
            response = api.inbox(req)
            self.assertEqual(response.status_code, 200)
            payload = json.loads(response.content)['session']
            self.assertEqual([c['learnerProfileId'] for c in payload['candidates']], [expected_id])
            payloads.append(payload)
        self.assertEqual(payloads[0]['participants'][0]['email'], payloads[1]['participants'][0]['email'])
        self.assertIsNone(payloads[0]['participants'][0]['suggestedLearnerProfileId'])
        self.assertEqual(payloads[1]['participants'][0]['suggestedLearnerProfileId'], 2)

    @patch.object(api, 'coach_modules', return_value={'M1': {1}, 'M2': {3}})
    @patch.object(api, 'saved_session')
    @patch.object(api.results, 'link_attendance_alias')
    def test_own_learner_in_another_module_cannot_be_linked(self, writer, saved, modules):
        req = self.authorized(self.factory.post('/', json.dumps({
            'moduleId': 'M1', 'learnerProfileId': 3, 'aliasEmail': 'guest@example.test',
        }), content_type='application/json'))
        self.assertEqual(api.link(req, 'S1', 1).status_code, 403)
        saved.assert_not_called()
        writer.assert_not_called()

    @patch.object(api, 'coach_modules', side_effect=[{'M1': {1}}, {'M1': {3}}])
    @patch.object(api, 'saved_session', side_effect=lambda *args: session())
    @patch.object(api.results, 'link_attendance_alias')
    def test_reassigned_learner_is_rechecked_after_opening_the_page(self, writer, saved, modules):
        req = self.authorized(self.factory.get('/',
            {'seriesId': 'S1', 'moduleId': 'M1', 'sessionNumber': 1}))
        self.assertEqual(api.inbox(req).status_code, 200)
        req = self.authorized(self.factory.post('/', json.dumps({
            'moduleId': 'M1', 'learnerProfileId': 1, 'aliasEmail': 'guest@example.test',
        }), content_type='application/json'))
        self.assertEqual(api.link(req, 'S1', 1).status_code, 403)
        writer.assert_not_called()

    @patch.object(api, 'coach_modules', return_value={'M1': {1}})
    @patch.object(api.results, 'link_attendance_alias')
    def test_foreign_learner_cannot_be_linked(self, writer, modules):
        req = self.authorized(self.factory.post('/', json.dumps({'moduleId': 'M1', 'learnerProfileId': 2}), content_type='application/json'))
        self.assertEqual(api.link(req, 'S1', 1).status_code, 403)
        writer.assert_not_called()

    @patch.object(api, 'coach_modules')
    def test_learner_role_and_forged_owner_are_refused_before_reads(self, modules):
        req = self.authorized(self.factory.get('/'), role='learner')
        self.assertEqual(api.inbox(req).status_code, 403)
        req = self.authorized(self.factory.get('/', {'ownerEmail': 'other@example.test'}))
        self.assertEqual(api.inbox(req).status_code, 403)
        modules.assert_not_called()

    @patch.object(api, 'coach_modules')
    def test_admin_view_as_cannot_write_as_coach(self, modules):
        req = self.authorized(self.factory.post('/?viewAsCoach=coach@example.test', '{}', content_type='application/json'),
                              access='super-admin', view_as=True)
        self.assertEqual(api.link(req, 'S1', 1).status_code, 403)
        modules.assert_not_called()

    @patch.object(api, 'coach_modules', return_value={'M1': {1}})
    @patch.object(api, 'saved_session', return_value={**session(), 'reportReady': False})
    @patch.object(api.results, 'link_attendance_alias')
    def test_unfinished_report_cannot_be_linked(self, writer, saved, modules):
        req = self.authorized(self.factory.post('/', json.dumps({'moduleId': 'M1', 'learnerProfileId': 1}), content_type='application/json'))
        self.assertEqual(api.link(req, 'S1', 1).status_code, 409)
        writer.assert_not_called()

    @patch.object(api, 'link_scope', return_value={1})
    @patch.object(api.results, 'effective_module_register_rows', return_value=[])
    @patch.object(api.results, 'read')
    def test_original_staff_link_url_cannot_bypass_coach_scope(self, read, roster, scope):
        read.side_effect = [[{'id': 'O1', 'module_catalogue_id': 'M1'}],
                            [{'learner_profile_id': 2, 'learner_email': 'other@example.test'}]]
        req = self.factory.post('/', json.dumps({'moduleId': 'M1', 'learnerProfileId': 2}), content_type='application/json')
        req.login_account = SimpleNamespace(subject_type='staff')
        self.assertEqual(unwrap(api.results.link_attendance_alias)(req, 'S1', 1).status_code, 403)
        scope.assert_called_once_with(req, 'M1')

    @patch.object(api, 'coach_modules', return_value={'M1': {1}})
    @patch.object(api, 'saved_session', side_effect=lambda *a: session())
    @patch.object(api.results, 'link_attendance_alias', return_value=JsonResponse({'ok': True}))
    def test_own_learner_current_unmatched_identity_uses_common_writer(self, writer, saved, modules):
        req = self.authorized(self.factory.post('/', json.dumps({'moduleId': 'M1', 'learnerProfileId': 1,
            'aliasEmail': 'guest@example.test', 'sourceRecordIds': ['R1']}), content_type='application/json'))
        self.assertEqual(api.link(req, 'S1', 1).status_code, 200)
        writer.assert_called_once_with(req, 'S1', 1)

    @patch.object(api, 'coach_modules', return_value={'M1': {1}})
    @patch.object(api, 'saved_session', side_effect=lambda *a: {**session(), 'unmatchedAttendance': []})
    @patch.object(api.results, 'link_attendance_alias')
    def test_already_reviewed_identity_cannot_be_submitted_from_stale_page(self, writer, saved, modules):
        req = self.authorized(self.factory.post('/', json.dumps({'moduleId': 'M1', 'learnerProfileId': 1,
            'aliasEmail': 'guest@example.test'}), content_type='application/json'))
        self.assertEqual(api.link(req, 'S1', 1).status_code, 409)
        writer.assert_not_called()

    @patch.object(api, 'coach_modules')
    def test_missing_csrf_is_rejected(self, modules):
        req = self.authorized(self.factory.post('/', '{}', content_type='application/json'))
        req._dont_enforce_csrf_checks = False
        self.assertEqual(api.link(req, 'S1', 1).status_code, 403)
        modules.assert_not_called()

    @patch.object(api, 'review_targets')
    @patch.object(api.results, 'read', return_value=[{'id': 'S1'}])
    @patch.object(api.results, 'result_rows')
    def test_pending_list_finds_old_cases_without_empty_pages_and_batches_series(self, result_rows, read, targets):
        targets.return_value = [{'seriesId': 'S1', 'sessionNumber': number, 'moduleId': 'M1'} for number in range(13, 0, -1)]
        result_rows.return_value = [{**session(), 'sessionNumber': number, 'id': f'O{number}',
            'unmatchedAttendance': session()['unmatchedAttendance'] if number in (1, 14) else []}
            for number in range(1, 15)]
        pending = api.pending_reviews({'M1': {1}})
        self.assertEqual([row['sessionNumber'] for row in pending], [1])
        self.assertEqual([c['learnerProfileId'] for c in pending[0]['candidates']], [1])
        result_rows.assert_called_once()

    @patch.object(api, 'coach_modules', return_value={'M1': {1}})
    @patch.object(api, 'pending_reviews')
    def test_card_and_paginated_list_have_the_same_total(self, pending, modules):
        pending.return_value = [api.review_payload({**session(), 'id': f'O{i}'}, 'M1', {1}) for i in range(12)]
        req = self.authorized(self.factory.get('/', {'summary': '1'}))
        card = json.loads(api.inbox(req).content)
        self.assertEqual(card['summary'], {'participants': 12, 'sessions': 12})
        self.assertNotIn('sessions', card)
        req = self.authorized(self.factory.get('/', {'page': 1}))
        listing = json.loads(api.inbox(req).content)
        self.assertEqual(listing['summary'], card['summary'])
        self.assertEqual(len(listing['sessions']), 10)
        self.assertTrue(listing['hasNext'])
        pending.assert_called_with({'M1': {1}})

    @patch.object(api, 'review_targets', return_value=[])
    @patch.object(api.results, 'read')
    def test_empty_caseload_does_not_read_any_session(self, read, targets):
        self.assertEqual(api.pending_reviews({}), [])
        read.assert_not_called()


class NoticeTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        db = connections['default']
        if db.vendor != 'sqlite' or db.settings_dict['NAME'] != ':memory:':
            raise RuntimeError('This suite requires the isolated in-memory runner.')
        with db.schema_editor() as editor:
            editor.create_model(Notice)
            editor.create_model(Settings)

    @classmethod
    def tearDownClass(cls):
        with connections['default'].schema_editor() as editor:
            editor.delete_model(Notice)
            editor.delete_model(Settings)
        super().tearDownClass()

    def setUp(self):
        Notice.objects.using('default').all().delete()
        Settings.objects.using('default').all().delete()
        Settings.objects.using('default').create(pk=1, starts_at=NOW-timedelta(days=1))

    def notice(self):
        return Notice.objects.using('default').create(occurrence_id='O1', series_id='S1', session_number=1, module_ids=['M1'], coach_email=OWNER)

    def delivery_mocks(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(mail, 'coach_owners', return_value={OWNER}))
        stack.enter_context(patch.object(mail, 'coach_modules', return_value={'M1': {1}}))
        saved = stack.enter_context(patch.object(mail, 'saved_session', side_effect=lambda *a: session()))
        return saved

    def test_rollout_excludes_old_future_and_unfinished_sessions(self):
        row = session()
        self.assertTrue(mail.eligible(row, NOW-timedelta(days=1), NOW))
        self.assertFalse(mail.eligible(row, NOW, NOW))
        self.assertFalse(mail.eligible(row, NOW-timedelta(days=1), NOW-timedelta(hours=2)))
        self.assertFalse(mail.eligible({**row, 'reportReady': False}, NOW-timedelta(days=1), NOW))

    def test_unique_notice_per_coach_session_module(self):
        self.notice()
        with self.assertRaises(IntegrityError), transaction.atomic(using='default'):
            self.notice()
        self.assertEqual(Notice.objects.count(), 1)

    @patch.object(mail.timezone, 'now', return_value=NOW)
    @patch.object(mail, 'review_targets', return_value=[{'moduleId': 'M1', 'sessionNumber': 1}])
    @patch.object(mail, 'saved_session', side_effect=lambda *a: session())
    @patch.object(mail, 'coach_owners', return_value={OWNER, 'second@example.test'})
    @patch.object(mail, 'coach_modules', side_effect=lambda owner: {'M1': {1 if owner == OWNER else 2}})
    @patch.object(mail.LearnerProfile, 'objects')
    def test_each_current_coach_receives_one_notice_even_after_resync(self, profiles, scopes, owners, saved, read, now):
        profiles.filter.return_value.values_list.return_value = [OWNER, 'second@example.test', 'unassigned@example.test']
        self.assertEqual(mail.queue_series('S1'), 2)
        self.assertEqual(mail.queue_series('S1'), 0)
        self.assertEqual(set(Notice.objects.values_list('coach_email', flat=True)), {OWNER, 'second@example.test'})

    @patch.object(mail.timezone, 'now', return_value=NOW)
    @patch.object(mail, 'review_targets', return_value=[{'moduleId': 'M1', 'sessionNumber': 1}])
    @patch.object(mail, 'saved_session', side_effect=lambda *a: session())
    @patch.object(mail, 'coach_owners', return_value={OWNER})
    @patch.object(mail.LearnerProfile, 'objects')
    def test_old_session_never_queues_even_when_discovered_again(self, profiles, owners, saved, read, now):
        Settings.objects.filter(pk=1).update(starts_at=NOW)
        self.assertEqual(mail.queue_series('S1'), 0)
        profiles.filter.assert_not_called()

    def test_successful_send_is_never_repeated(self):
        notice = self.notice(); self.delivery_mocks()
        sender = Mock(return_value=(True, 'accepted'))
        self.assertEqual(mail.deliver_pending(sender=sender, origin='https://lms.example.test'), 1)
        self.assertEqual(mail.deliver_pending(sender=sender, origin='https://lms.example.test'), 0)
        sender.assert_called_once()
        self.assertEqual(sender.call_args.kwargs['to'], OWNER)
        notice.refresh_from_db(); self.assertEqual(notice.state, 'sent')

    def test_shared_session_multiple_modules_produce_only_one_email(self):
        notice = self.notice(); self.delivery_mocks()
        Notice.objects.filter(pk=notice.pk).update(module_ids=['M1', 'M2'])
        sender = Mock(return_value=(True, 'accepted'))
        with patch.object(mail, 'coach_modules', return_value={'M1': {1}, 'M2': {1}}):
            self.assertEqual(mail.deliver_pending(sender=sender, origin='https://lms.example.test'), 1)
        sender.assert_called_once()
        body = sender.call_args.kwargs['html_body']
        self.assertIn('moduleId=M1', body)
        self.assertIn('moduleId=M2', body)

    def test_ambiguous_failure_is_not_automatically_retried(self):
        notice = self.notice(); self.delivery_mocks()
        sender = Mock(side_effect=TimeoutError)
        mail.deliver_pending(sender=sender, origin='https://lms.example.test')
        mail.deliver_pending(sender=sender, origin='https://lms.example.test')
        sender.assert_called_once()
        notice.refresh_from_db(); self.assertEqual(notice.state, 'failed')

    def test_stale_sending_claim_is_not_resent_after_process_restart(self):
        notice = self.notice(); self.delivery_mocks()
        Notice.objects.filter(pk=notice.pk).update(state='sending')
        sender = Mock()
        mail.deliver_pending(sender=sender, origin='https://lms.example.test')
        sender.assert_not_called()

    def test_resolved_participants_cancel_pending_notice(self):
        notice = self.notice()
        saved = self.delivery_mocks(); saved.side_effect = lambda *a: {**session(), 'unmatchedAttendance': []}
        sender = Mock()
        mail.deliver_pending(sender=sender, origin='https://lms.example.test')
        sender.assert_not_called()
        notice.refresh_from_db(); self.assertEqual(notice.state, 'cancelled')

    def test_changed_coach_assignment_cancels_pending_notice(self):
        notice = self.notice(); self.delivery_mocks()
        sender = Mock()
        with patch.object(mail, 'coach_modules', return_value={}):
            mail.deliver_pending(sender=sender, origin='https://lms.example.test')
        sender.assert_not_called()
        notice.refresh_from_db(); self.assertEqual(notice.state, 'cancelled')

    def test_email_escapes_evidence_and_uses_only_authenticated_review_links(self):
        body = mail.message(api.review_payload(session(), 'M1', {1}), 'https://lms.example.test')
        self.assertIn('&lt;Guest&gt;', body['html_body'])
        self.assertNotIn('<Guest>', body['html_body'])
        self.assertIn('/coach/attendance/unmatched?', body['html_body'])
        self.assertNotIn('/link', body['html_body'])
        self.assertNotIn('Other learner', body['html_body'])
        with self.assertRaises(ValueError):
            mail.message(api.review_payload(session(), 'M1', {1}), 'https://unsafe.test/?token=bad')

    def test_local_origin_is_allowed_only_for_explicit_test_messages(self):
        payload = api.review_payload(session(), 'M1', {1})
        with self.assertRaises(ValueError):
            mail.message(payload, 'http://localhost:3001')
        self.assertIn('local development app', mail.message(payload, 'http://localhost:3001', preview=True)['html_body'])
        with self.assertRaises(ValueError):
            mail.message(payload, 'http://external.example.test', preview=True)


class TestEmailCommandTests(TestCase):
    def setUp(self):
        from .management.commands import test_unmatched_attendance_email as command
        self.module = command
        self.command = command.Command(stdout=StringIO())
        self.options = dict(coach_email=OWNER, series_id='S1', session_number=1, module_id='M1',
                            origin='http://localhost:3001', send=False)
        stack = ExitStack(); self.addCleanup(stack.close)
        stack.enter_context(patch.object(command, 'coach_owners', return_value={OWNER}))
        self.scope = stack.enter_context(patch.object(command, 'coach_modules', return_value={'M1': {1}}))
        stack.enter_context(patch.object(command, 'saved_session', side_effect=lambda *a: session()))
        stack.enter_context(patch.object(command.email_azure, 'is_configured', return_value=True))
        self.sender = stack.enter_context(patch.object(command.email_azure, 'send_mail', return_value=(True, 'accepted')))

    def test_dry_run_never_sends(self):
        self.command.handle(**self.options)
        self.sender.assert_not_called()

    def test_explicit_send_only_targets_the_verified_coach(self):
        self.command.handle(**{**self.options, 'send': True})
        self.sender.assert_called_once()
        self.assertEqual(self.sender.call_args.kwargs['to'], OWNER)
        self.assertTrue(self.sender.call_args.kwargs['subject'].startswith('[TEST]'))

    def test_test_mode_cannot_bypass_caseload_scope(self):
        self.scope.return_value = {}
        with self.assertRaises(CommandError):
            self.command.handle(**{**self.options, 'send': True})
        self.sender.assert_not_called()

    def test_notification_import_or_transport_failure_does_not_escape_worker_hook(self):
        from curriculum_api.management.commands.process_session_results import sync_unmatched_attendance
        with patch.object(mail, 'sync_series', side_effect=RuntimeError('synthetic failure')):
            sync_unmatched_attendance('S1')
