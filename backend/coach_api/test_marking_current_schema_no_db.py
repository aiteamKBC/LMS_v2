"""Coach marking contracts, with synthetic identities and no database writes."""
import json
from datetime import datetime, timezone
from inspect import unwrap
from unittest.mock import MagicMock, patch

from django.db import DatabaseError
from django.test import RequestFactory, SimpleTestCase

from . import views


class MarkingCurrentSchemaTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.cursor = MagicMock()
        self.connection = MagicMock()
        self.connection.cursor.return_value.__enter__.return_value = self.cursor
        self.owners = [(7, 42, 'apprenticeship'), (42, 99, 'commercial')]
        manager = patch.object(views.LearnerProfile, 'objects').start()
        manager.annotate.return_value.filter.return_value.values_list.return_value = self.owners
        self.manager = manager
        patch.object(views, 'connections', {'enrolment': self.connection}).start()
        patch.object(views, 'fetch_owner_name', return_value='Example Coach').start()
        self.addCleanup(patch.stopall)

    def list_queue(self, **query):
        self.cursor.fetchone.side_effect = [(0, 0, 0, 0, 0, 0, None), (0, 0), (0,)]
        self.cursor.fetchall.return_value = []
        request = self.factory.get('/coach_api/coach/marking-queue', query)
        request.coach_email = 'coach@example.invalid'
        return unwrap(views.coach_marking_queue)(request)

    def test_dashboard_filter_uses_profile_id_even_when_an_enrolment_id_collides(self):
        response = self.list_queue(learnerId='42', status='pending', kind='reflection')
        self.assertEqual(response.status_code, 200)
        self.manager.annotate.return_value.filter.assert_called_once_with(coach_email_key='coach@example.invalid')
        for call in self.cursor.execute.call_args_list:
            sql, params = call.args
            self.assertIn('learner_id = any(%s)', sql)
            self.assertIn('learner_id = %s', sql)
            self.assertIn('reflection_owner.learner_type', sql)
            self.assertIn(42, params)
            self.assertNotIn(7, params)

    def test_legacy_filter_keeps_its_explicit_enrolment_namespace(self):
        self.assertEqual(self.list_queue(learner='42').status_code, 200)
        for call in self.cursor.execute.call_args_list:
            self.assertIn(7, call.args[1])
            self.assertIn('apprenticeship', call.args[1])

    def test_other_coachs_profile_is_empty_without_querying_submissions(self):
        response = self.list_queue(learnerId='1234')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['items'], [])
        self.cursor.execute.assert_not_called()

    def test_invalid_profile_identifier_is_rejected(self):
        for identifier in ('-1', 'abc', '0'):
            with self.subTest(identifier=identifier):
                self.assertEqual(self.list_queue(learnerId=identifier).status_code, 400)
        self.cursor.execute.assert_not_called()

    def test_all_types_remains_bounded_and_excludes_drafts_and_extra_activities(self):
        self.assertEqual(self.list_queue(status='all', page_size='100000').status_code, 200)
        sql, params = self.cursor.execute.call_args.args
        self.assertIn('limit %s offset %s', sql.lower())
        self.assertEqual(params[-2:], [100, 0])
        self.assertIn("activity_type <> 'extra_activity'", sql)
        self.assertIn("status is distinct from 'draft'", sql)
        self.assertNotIn('lower(btrim(activity_type))', sql)

    def test_search_and_display_resolve_the_canonical_name(self):
        self.assertEqual(self.list_queue(search='Synthetic learner').status_code, 200)
        sql, params = self.cursor.execute.call_args.args
        self.assertIn('owner.full_name', sql)
        self.assertIn('programme.programme_id=owner.programme_id', sql)
        self.assertNotIn('learner_name ilike', sql)
        self.assertIn('%Synthetic learner%', params)

    def test_missing_schema_remains_an_error_not_a_successful_empty_queue(self):
        self.cursor.execute.side_effect = DatabaseError('private column detail')
        with patch.object(views.logger, 'exception'):
            response = self.list_queue()
        self.assertEqual(response.status_code, 502)
        self.assertEqual(json.loads(response.content)['error'], 'marking_queue_unavailable')
        self.assertNotIn('private column detail', response.content.decode())

    def test_decision_preserves_audit_shape_and_canonical_tally_owner(self):
        values = dict.fromkeys(views.SUBMISSION_AUDIT_COLUMNS)
        values.update(id='00000000-0000-0000-0000-000000000007', learner_kind='apprenticeship',
                      learner_id=7, status='accepted', reviewed_at=datetime.now(timezone.utc))
        row = tuple(values[column] for column in views.SUBMISSION_AUDIT_COLUMNS)
        self.cursor.fetchone.return_value = row
        request = self.factory.patch('/coach_api/coach/marking-queue/' + values['id'],
                                     data=json.dumps({'decision': 'accepted', 'feedback': 'Reviewed.'}),
                                     content_type='application/json')
        request.coach_email = 'coach@example.invalid'
        with patch.object(views, 'record_submission_row') as audit, \
             patch('learner_api.marking_tally.refresh_tally_for_submission') as tally:
            response = unwrap(views.coach_marking_queue)(request, values['id'])
        self.assertEqual(response.status_code, 200)
        audit.assert_called_once_with(row)
        tally.assert_called_once_with('apprenticeship', 7)
        sql, params = self.cursor.execute.call_args.args
        self.assertIn('returning ' + views.MARKING_AUDIT_SQL, sql)
        self.assertIn('owner.full_name', sql)
        self.assertIn('programme.name', sql)
        self.assertIn('learner_id = any(%s)', sql)
        set_clause = sql.split('set ', 1)[1].split('where ', 1)[0]
        self.assertNotIn('full_submission', set_clause)
        self.assertNotIn('ksb_codes', set_clause)
        self.assertIn([7, 42], params)

    def test_unowned_decision_is_not_audited_or_counted(self):
        self.cursor.fetchone.return_value = None
        request = self.factory.patch('/coach_api/coach/marking-queue/missing',
                                     data=json.dumps({'decision': 'accepted'}), content_type='application/json')
        request.coach_email = 'coach@example.invalid'
        with patch.object(views, 'record_submission_row') as audit, \
             patch('learner_api.marking_tally.refresh_tally_for_submission') as tally:
            response = unwrap(views.coach_marking_queue)(request, '00000000-0000-0000-0000-000000000008')
        self.assertEqual(response.status_code, 404)
        audit.assert_not_called()
        tally.assert_not_called()
