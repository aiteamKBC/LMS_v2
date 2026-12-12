from copy import deepcopy
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from . import assignment_amendments as amendments
from .assignment_attempts import HISTORY_KEY

NOW = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
SUBMISSION_ID = '10000000-0000-4000-8000-000000000001'
FILE_ID = '10000000-0000-4000-8000-000000000002'
ANSWER = ' '.join(['Example'] * 120)


class AssignmentWindowTests(SimpleTestCase):
    def test_window_is_24_elapsed_hours_and_never_resets_after_amendments(self):
        for start in [NOW - timedelta(hours=23, minutes=59), datetime(2026, 10, 25, 0, tzinfo=timezone.utc)]:
            with self.subTest(start=start):
                edited = {'assignmentAmendments': [{'amendedAt': NOW.isoformat()}]}
                state = amendments.assignment_edit_state(edited, 'submitted_for_tutor_review', start, now=start + timedelta(hours=23))
                self.assertTrue(state['canEdit'])
                self.assertEqual(state['expiresAt'], (start + timedelta(hours=24)).isoformat())
                self.assertEqual(state['revision'], 1)
                self.assertFalse(amendments.assignment_edit_state(edited, 'submitted_for_tutor_review', start, now=start + timedelta(hours=24))['canEdit'])

    def test_all_reviewed_statuses_and_imports_are_locked(self):
        for status in ['accepted', 'partial', 'rejected', 'referred', 'returned', 'escalated', 'completed', 'draft']:
            self.assertFalse(amendments.assignment_edit_state({}, status, NOW, now=NOW)['canEdit'])
        for origin in ['imported_legacy', 'classified_legacy', 'coach']:
            self.assertFalse(amendments.assignment_edit_state({'submissionOrigin': origin}, 'submitted_for_tutor_review', NOW, now=NOW)['canEdit'])
        self.assertFalse(amendments.assignment_edit_state({}, 'submitted_for_tutor_review', NOW, NOW, now=NOW)['canEdit'])

    def test_invalid_missing_naive_and_future_dates_fail_closed(self):
        for date in [None, '', 'invalid', NOW.replace(tzinfo=None), NOW + timedelta(seconds=1)]:
            self.assertFalse(amendments.assignment_edit_state({}, 'submitted_for_tutor_review', date, now=NOW)['canEdit'])


class AssignmentAmendmentApiTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.connection = MagicMock()
        self.cursor = self.connection.cursor.return_value.__enter__.return_value
        self.stored = {'assignmentAnswer': ANSWER, 'actualTimeHours': '2', 'signedDeclaration': True,
                       'monthlyAssignment': {'month': '2026-11', 'answerFile': {'id': 'old-answer', 'name': 'Original.pdf'},
                           'evidence': [{'id': 'old-file', 'name': 'Evidence.pdf', 'points': '1'}],
                           'uploadedPresentation': {'id': 'old-deck', 'name': 'Slides.pptx'}, 'meetingKey': 'unchanged'},
                       'evidenceFiles': ['Original.pdf', 'Evidence.pdf', 'Slides.pptx'],
                       HISTORY_KEY: [{'status': 'rejected', 'content': {'assignmentAnswer': 'Earlier answer'}}]}
        self.start = NOW - timedelta(hours=1)
        self.row = ('submitted_for_tutor_review', self.stored, self.start, None, '', '')
        self.cursor.fetchone.side_effect = lambda: self.row if 'SELECT status' in self.cursor.execute.call_args.args[0] else (SUBMISSION_ID,)
        self.cursor.fetchall.return_value = [(FILE_ID, 'Additional.pdf')]
        self.account = SimpleNamespace(role='learner', subject_id=101)
        self.audit = self.enterContext(patch.object(amendments, 'record_submission_row'))
        self.enterContext(patch.object(amendments, 'connections', {'enrolment': self.connection}))
        self.enterContext(patch.object(amendments, 'transaction', SimpleNamespace(atomic=lambda **_: nullcontext())))
        self.enterContext(patch.object(amendments.timezone, 'now', return_value=NOW))
        self.enterContext(patch('login.permissions._auth_gate_enabled', return_value=True))
        self.enterContext(patch('login.permissions.authenticate_request', side_effect=lambda _: self.account))
        self.enterContext(patch('login.permissions.session_unreadable', return_value=False))
        self.enterContext(patch('login.permissions.audit_admin_learner_action'))
        self.enterContext(patch('login.permissions.coach_owns_learner', return_value=False))
        self.enterContext(patch('login.permissions.staff_owns_learner', return_value=False))

    def request(self, **changes):
        payload = {'learnerKind': 'apprenticeship', 'learnerId': '101', 'activityId': 'assignment-1',
                   'submissionId': SUBMISSION_ID, 'revision': 0, 'assignmentAnswer': ANSWER + ' More detail.', 'addedFileIds': [FILE_ID]}
        payload.update(changes)
        return amendments.amend_assignment(self.factory.patch('/learner_api/reflection/submissions/', data=json.dumps(payload), content_type='application/json'))

    def writes(self):
        return [call.args for call in self.cursor.execute.call_args_list if call.args[0].startswith('UPDATE')]

    def test_both_kinds_save_same_attempt_preserving_original_time_and_files(self):
        before = deepcopy(self.stored)
        for kind in ['commercial', 'apprenticeship']:
            with self.subTest(kind=kind):
                self.cursor.reset_mock()
                response = self.request(learnerKind=kind)
                self.assertEqual(response.status_code, 200)
                sql, params = self.writes()[0]
                updated = json.loads(params[0])
                self.assertEqual(params[2:], [SUBMISSION_ID, kind, '101', 'assignment-1'])
                self.assertEqual(updated[HISTORY_KEY], before[HISTORY_KEY])
                self.assertEqual(updated['actualTimeHours'], '2')
                self.assertEqual(updated['monthlyAssignment']['answerFile'], before['monthlyAssignment']['answerFile'])
                self.assertEqual(updated['monthlyAssignment']['uploadedPresentation'], before['monthlyAssignment']['uploadedPresentation'])
                self.assertEqual(updated['monthlyAssignment']['evidence'][0], before['monthlyAssignment']['evidence'][0])
                self.assertEqual(updated['monthlyAssignment']['evidence'][-1]['id'], FILE_ID)
                self.assertEqual(updated['assignmentAmendments'][0]['previousAnswer'], ANSWER)
                self.assertEqual(updated['monthlyAssignment']['meetingKey'], 'unchanged')
                self.assertNotIn('submitted_at =', sql.lower())
                self.assertIn('clock_timestamp()', sql)
                body = json.loads(response.content)
                self.assertEqual(len(body['submissionAttempts']), 2)
                self.assertEqual(body['submissionAttempts'][-1]['submittedAt'], self.start.isoformat())
                self.assertEqual(body['assignmentEdit']['expiresAt'], (self.start + timedelta(hours=24)).isoformat())
                self.assertEqual(body['assignmentEdit']['revision'], 1)
        self.assertEqual(self.stored, before)

    def test_rejects_expired_or_reviewed_submission_before_any_write(self):
        for status, submitted, reviewed in [('accepted', self.start, NOW), ('rejected', self.start, NOW),
                ('submitted_for_tutor_review', NOW - timedelta(hours=24), None), ('submitted_for_tutor_review', self.start, NOW)]:
            self.cursor.reset_mock()
            self.row = (status, self.stored, submitted, reviewed, '', '')
            self.assertEqual(self.request().status_code, 409)
            self.assertFalse(self.writes())

    def test_rechecks_deadline_in_final_update(self):
        self.cursor.fetchone.side_effect = [self.row, None]
        response = self.request()
        self.assertEqual(response.status_code, 409)
        self.audit.assert_not_called()

    def test_stale_revision_cannot_overwrite_newer_answer(self):
        self.stored['assignmentAmendments'] = [{'previousAnswer': 'Original'}]
        self.assertEqual(self.request().status_code, 409)
        self.assertFalse(self.writes())

    def test_file_ownership_and_scan_status_are_verified_in_one_bounded_query(self):
        self.cursor.fetchall.return_value = []
        self.assertEqual(self.request().status_code, 400)
        self.assertFalse(self.writes())
        sql, args = self.cursor.execute.call_args.args
        self.assertIn("status='approved'", sql)
        self.assertIn('section_ref=%s', sql)
        self.assertEqual(args, ['apprenticeship', '101', 'assignment-1', [FILE_ID]])

    def test_removal_replacement_and_forged_metadata_are_refused(self):
        for field, value in [('monthlyAssignment', {'evidence': []}), ('removedFileIds', ['old-file']),
                             ('submittedAt', NOW.isoformat()), ('assignmentEdit', {'canEdit': True}), ('status', 'draft')]:
            self.assertEqual(self.request(**{field: value}).status_code, 400)
        self.assertFalse(self.writes())

    def test_short_answer_cannot_bypass_existing_completeness_rule(self):
        self.stored['monthlyAssignment'].pop('answerFile')
        self.assertEqual(self.request(assignmentAnswer='Too short').status_code, 400)
        self.assertFalse(self.writes())

    def test_noop_does_not_create_a_revision_or_change_submission(self):
        response = self.request(assignmentAnswer=ANSWER, addedFileIds=[])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['assignmentEdit']['revision'], 0)
        self.assertFalse(self.writes())

    def test_unauthenticated_other_learner_and_unrelated_roles_are_denied(self):
        for account, expected in [(None, 401), (SimpleNamespace(role='learner', subject_id=202), 404),
                                  (SimpleNamespace(role='employer', subject_id=101), 403), (SimpleNamespace(role='staff', subject_id=1), 403)]:
            self.account = account
            self.assertEqual(self.request().status_code, expected)
        self.connection.cursor.assert_not_called()

    def test_admin_keeps_the_same_review_and_time_limits(self):
        self.account = SimpleNamespace(role='admin', subject_id=1)
        self.row = ('accepted', self.stored, self.start, NOW, 'Reviewed', 'Coach')
        self.assertEqual(self.request().status_code, 409)
        self.assertFalse(self.writes())

    def test_current_read_exposes_edit_window_but_archived_attempt_stays_locked(self):
        from . import reflection_submissions
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [(301,)]  # Canonical profile, distinct from route 101.
        cursor.fetchone.return_value = (SUBMISSION_ID, self.row[0], self.stored, '', '', None, self.start)
        query = {'learnerKind': 'apprenticeship', 'learnerId': '101', 'activityType': 'assignment', 'activityId': 'assignment-1'}
        with patch.object(reflection_submissions, 'connections', {'enrolment': connection}):
            response = reflection_submissions.create_reflection_submission(self.factory.get('/learner_api/reflection/submissions/', query))
            self.assertEqual(response.status_code, 200)
            self.assertTrue(json.loads(response.content)['submission']['assignmentEdit']['canEdit'])
            response = reflection_submissions.create_reflection_submission(self.factory.get('/learner_api/reflection/submissions/', {**query, 'attempt': '1'}))
            historical = json.loads(response.content)['submission']
            self.assertTrue(historical['locked'])
            self.assertNotIn('assignmentEdit', historical)

    def test_patch_dispatch_keeps_real_owner_permission_gate(self):
        from .reflection_submissions import create_reflection_submission
        request = self.factory.patch('/learner_api/reflection/submissions/', data=json.dumps({'learnerId': '202'}), content_type='application/json')
        self.assertEqual(create_reflection_submission(request).status_code, 404)
        self.connection.cursor.assert_not_called()

    def test_both_old_and_added_files_remain_retained_after_amendment(self):
        from .evidence_retention import retained_by_submission
        self.assertEqual(self.request().status_code, 200)
        updated = json.loads(self.writes()[0][1][0])
        rows = [('assignment-1', self.row[0], updated, updated['evidenceFiles'])]
        for identity, name in [('old-answer', 'Original.pdf'), ('old-file', 'Evidence.pdf'), ('old-deck', 'Slides.pptx'), (FILE_ID, 'Additional.pdf')]:
            self.assertTrue(retained_by_submission(rows, identity, name, 'assignment-1'))
