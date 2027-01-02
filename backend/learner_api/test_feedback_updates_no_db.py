"""Learner notification of edited feedback: synthetic rows, mocked cursor."""
import json
from datetime import datetime, timedelta, timezone
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.test import RequestFactory, SimpleTestCase

from learner_api import feedback_updates as updates
from learner_api.assignment_attempts import submission_attempts
from learner_api.feedback_amendments import FEEDBACK_AMENDMENTS_KEY, feedback_updated_at
from login import advanced_admin

SUBMITTED = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
REVIEWED = SUBMITTED + timedelta(days=1)
EDITED = SUBMITTED + timedelta(days=2)


def entry(edited=EDITED, reviewed=REVIEWED, reason='feedback_edited'):
    return {'editedAt': edited.isoformat(), 'editedBy': 'Private Coach', 'reason': reason,
            'previousFeedback': 'Private old text', 'reviewedAt': reviewed.isoformat()}


class FeedbackUpdatedAtTests(SimpleTestCase):
    def at(self, rows, status='accepted', submitted=SUBMITTED):
        return feedback_updated_at({FEEDBACK_AMENDMENTS_KEY: rows}, status, submitted)

    def test_edits_and_changed_decisions_count_but_a_new_review_does_not(self):
        self.assertEqual(self.at([entry()]), EDITED)
        self.assertEqual(self.at([entry(reason='decision_changed')]), EDITED)
        # Reviewed, resubmitted, then reviewed again: a first review of new work.
        self.assertIsNone(self.at([entry(reason='decision_changed')], submitted=REVIEWED + timedelta(hours=1)))
        self.assertIsNone(self.at([entry()], status='submitted_for_tutor_review'))
        self.assertIsNone(self.at([]))
        self.assertIsNone(self.at([{'editedAt': 'not a date'}, {'editedAt': '2026-99-99T00:00:00'}]))

    def test_attempt_carries_the_time_but_not_the_old_text(self):
        attempts = submission_attempts({FEEDBACK_AMENDMENTS_KEY: [entry()]}, 'accepted', SUBMITTED, 'New', 'Coach', REVIEWED)
        self.assertEqual(attempts[0]['feedbackUpdatedAt'], EDITED.isoformat())
        self.assertNotIn('Private', json.dumps(attempts))


class FeedbackUpdatesEndpointTests(SimpleTestCase):
    def get(self, kind='commercial', now=EDITED + timedelta(days=1)):
        later = entry(edited=EDITED + timedelta(hours=1))
        cursor = MagicMock()
        cursor.fetchall.return_value = [
            ('S1', 'assignment', 'C1', 'Report', 'accepted', SUBMITTED, json.dumps([entry()])),
            ('E1', 'extra_activity', 'extra:E1', 'Extra', 'accepted', SUBMITTED, [later])]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch('learner_api.canonical_learning.require_profile', return_value={'id': 701, 'learner_type': 'commercial'}), \
             patch.object(updates, 'connections', {'enrolment': connection}), \
             patch.object(updates.timezone, 'now', return_value=now):
            return unwrap(updates.feedback_updates)(RequestFactory().get('/'), kind, 42), cursor

    def test_newest_first_scoped_to_the_owner_without_private_history(self):
        response, cursor = self.get()
        body = json.loads(response.content)
        self.assertEqual([row['activityId'] for row in body['updates']], ['extra:E1', 'C1'])
        self.assertNotIn('Private', response.content.decode())
        sql, params = cursor.execute.call_args.args
        self.assertIn('learner_id=%s AND learner_kind=%s', sql)
        self.assertEqual(params[1:3], [701, 'commercial'])

    def test_old_updates_and_unknown_learner_kind(self):
        self.assertEqual(json.loads(self.get(now=EDITED + timedelta(days=40))[0].content), {'updates': []})
        response, cursor = self.get('other')
        self.assertEqual(response.status_code, 400)
        cursor.execute.assert_not_called()


class AdvancedAdminArchiveTests(SimpleTestCase):
    def test_admin_decision_keeps_replaced_feedback_in_the_same_update(self):
        request = RequestFactory().patch('/', json.dumps({'decision': 'accepted', 'feedback': 'New text'}),
                                         content_type='application/json')
        request.login_account = SimpleNamespace(display_name='Example Admin', email='')
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch('login.advanced_admin._profile_in_scope', return_value=SimpleNamespace(pk=7, enrolment_id=42, learner_type='commercial')), \
             patch('login.advanced_admin.connections', {'enrolment': connection}):
            self.assertEqual(advanced_admin.learner_submissions.__wrapped__(request, 7, uuid4()).status_code, 404)
        cursor.execute.assert_called_once()
        sql, params = cursor.execute.call_args.args
        self.assertEqual(sql.count('%s'), len(params))
        self.assertIn("'previousFeedback',coach_feedback", sql)
        archived = json.loads(params[7])
        self.assertEqual((archived['editedBy'], archived['reason']), ('Example Admin (Advanced Admin)', 'decision_changed'))
