"""Editing reviewed feedback: synthetic records, mocked cursor, no database."""
import json
from contextlib import nullcontext
from datetime import datetime, timezone
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from coach_api import feedback_edit
from learner_api import personal_learning_review as personal
from learner_api.assignment_attempts import attempt_document, preserve_attempts
from learner_api.feedback_amendments import FEEDBACK_AMENDMENTS_KEY, feedback_revision, feedback_state

REVIEWED = datetime(2026, 12, 16, 10, tzinfo=timezone.utc)
SID = '00000000-0000-4000-8000-000000000001'


def make_request(**extra):
    request = RequestFactory().patch('/coach_api/coach/marking-queue/' + SID)
    request.coach_email = 'coach@example.invalid'
    request.coach_staff = SimpleNamespace(username='Example Coach', email='coach@example.invalid')
    for key, value in {'coach_view_as': False, 'coach_view_as_admin': None, **extra}.items():
        setattr(request, key, value)
    return request


class OfficialFeedbackEditTests(SimpleTestCase):
    def setUp(self):
        self.cursor = MagicMock()
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = self.cursor
        for patcher in (patch.object(feedback_edit, 'connections', {'enrolment': connection}),
                        patch.object(feedback_edit.transaction, 'atomic', return_value=nullcontext()),
                        patch.object(feedback_edit, 'record_submission_row')):
            patcher.start()
            self.addCleanup(patcher.stop)

    def save(self, row, payload, request=None, learners=(7,)):
        self.cursor.fetchone.side_effect = [row, ('audited',)]
        response = feedback_edit.save_feedback_edit(request or make_request(), SID, list(learners), payload)
        return response.status_code, json.loads(response.content)

    def row(self, status='accepted', feedback='Old text', reviewed_at=REVIEWED, content=None):
        return (status, feedback, 'Example Coach', reviewed_at, content or {'assignmentAnswer': 'Answer'})

    def test_edit_changes_only_the_text_and_records_the_old_one(self):
        code, body = self.save(self.row(), {'feedback': '<p>New text</p><script>x()</script>', 'reviewedBy': 'Forged',
                                            'revision': feedback_revision('Old text', REVIEWED, 0)})
        self.assertEqual(code, 200)
        self.assertEqual(body['coachFeedback'], '<p>New text</p>')
        self.assertEqual(body['status'], 'accepted')
        self.assertEqual(body['feedbackHistory'][0]['previousFeedback'], 'Old text')
        self.assertEqual(body['feedbackHistory'][0]['editedBy'], 'Example Coach')
        sql, params = self.cursor.execute.call_args.args
        assigned = sql.split('SET ', 1)[1].split('WHERE ', 1)[0]
        for column in ('status', 'reviewed_by', 'reviewed_at'):
            self.assertNotIn(column + '=', assigned)
        self.assertIn('learner_id=ANY(%s)', sql)
        self.assertEqual(json.loads(params[2])[0]['reviewedAt'], REVIEWED.isoformat())

    def test_view_as_admin_is_recorded_as_themselves(self):
        request = make_request(coach_view_as=True, coach_view_as_admin=SimpleNamespace(username='Example Admin', email=''))
        _, body = self.save(self.row(), {'feedback': 'New', 'revision': feedback_revision('Old text', REVIEWED, 0)}, request)
        self.assertEqual(body['feedbackHistory'][0]['editedBy'], 'Example Admin (for Example Coach)')

    def test_refusals_never_write(self):
        good = feedback_revision('Old text', REVIEWED, 0)
        cases = [
            (None, {'feedback': 'New', 'revision': good}, 404),
            (self.row(status='submitted_for_tutor_review'), {'feedback': 'New', 'revision': good}, 409),
            (self.row(reviewed_at=None), {'feedback': 'New', 'revision': good}, 409),
            (self.row(content={'ksbReview': {'status': 'pending'}}), {'feedback': 'New', 'revision': good}, 409),
            (self.row(), {'feedback': 'New', 'revision': 'stale'}, 409),
            (self.row(), {'feedback': 'Old text', 'revision': good}, 400),
        ]
        for row, payload, expected in cases:
            with self.subTest(expected=expected, payload=payload):
                self.cursor.execute.reset_mock()
                self.assertEqual(self.save(row, payload)[0], expected)
                self.assertEqual(self.cursor.execute.call_count, 1)
        self.cursor.execute.reset_mock()
        self.assertEqual(self.save(self.row(), {'feedback': '<p> </p>', 'revision': good})[0], 400)
        self.assertEqual(self.save(self.row(), {'feedback': 'New', 'revision': good}, learners=())[0], 404)
        self.cursor.execute.assert_not_called()


class FeedbackHistoryPrivacyTests(SimpleTestCase):
    def test_resubmission_archives_history_and_learner_attempt_hides_it(self):
        stored = {'assignmentAnswer': 'One', FEEDBACK_AMENDMENTS_KEY: [{'previousFeedback': 'Private old text'}]}
        incoming = dict(stored)
        preserve_attempts(incoming, stored, status='referred', feedback='Now', reviewed_at=REVIEWED)
        self.assertNotIn(FEEDBACK_AMENDMENTS_KEY, incoming)
        self.assertIn('Private old text', json.dumps(incoming))
        self.assertNotIn('Private old text', json.dumps(attempt_document(incoming, 1, 'draft')))

    def test_corrupt_history_does_not_break_the_page(self):
        self.assertEqual(feedback_state({FEEDBACK_AMENDMENTS_KEY: 'bad'}, 'accepted', 'x', REVIEWED)['feedbackHistory'], [])


class PersonalFeedbackEditTests(SimpleTestCase):
    def test_edit_keeps_decision_and_history(self):
        submission = {'id': SID, 'status': 'accepted', 'version': 2, 'coachFeedback': 'Old', 'reviewedAt': '2026-12-16',
                      'reviewedBy': 'Example Coach', 'reviewHistory': [{'decision': 'accepted', 'feedback': 'Old'}]}
        state = {'submissions': {'a': submission}, 'progress': [{'submissionId': SID, 'passed': True, 'coachFeedback': 'Old'}]}
        actor = SimpleNamespace(id=1, display_name='Example Coach', email='')
        with self.assertRaises(ValueError):
            personal.edit_feedback(state, SID, {'feedback': 'New', 'revision': '1'}, actor, {'id': 9})
        personal.edit_feedback(state, SID, {'feedback': 'New', 'revision': '2'}, actor, {'id': 9})
        self.assertEqual((submission['status'], submission['reviewedAt'], submission['version']), ('accepted', '2026-12-16', 3))
        self.assertEqual(state['progress'][0], {'submissionId': SID, 'passed': True, 'coachFeedback': 'New'})
        item = personal.submission_item({'learner': 'Sample', 'accountId': 1, 'moduleId': 'M'}, submission)
        self.assertEqual([row['previousFeedback'] for row in item['feedbackHistory']], ['Old'])
