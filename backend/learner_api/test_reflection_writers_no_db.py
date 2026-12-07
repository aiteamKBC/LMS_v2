"""Reflection write contracts against canonical ownership, without database I/O."""
import json
import re
from inspect import unwrap
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from . import reflection_submissions as reflections
from . import marking_queue_entry as queue
from .submission_audit import SUBMISSION_AUDIT_COLUMNS, SUBMISSION_AUDIT_SQL


def insert_values(cursor):
    sql, params = next(call.args for call in cursor.execute.call_args_list
                       if 'insert into "Learner"."learning_reflection_submissions"' in call.args[0])
    columns = re.search(r'learning_reflection_submissions"\s*\((.*?)\)\s*values', sql, re.S).group(1)
    columns = [value.strip() for value in columns.split(',')]
    assert sql.count('%s') == len(params)
    assert 'learner_name' not in columns and 'programme_name' not in columns
    return sql, dict(zip(columns, params))


class ReflectionWriterTests(SimpleTestCase):
    def connection(self, owners=((901,),), existing=None):
        cursor = MagicMock()
        cursor.fetchall.return_value = list(owners)
        cursor.fetchone.side_effect = [existing, ('saved-id',)]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        return {'enrolment': connection}, cursor

    def save(self, kind, owners=((901,),), existing=None):
        connections, cursor = self.connection(owners, existing)
        payload = {'learnerKind': kind, 'learnerId': '101', 'activityType': 'quiz',
                   'activityId': 'quiz-7', 'submissionMode': 'draft',
                   'learningReflection': 'Original work', 'learnerName': 'Untrusted name',
                   'programmeName': 'Untrusted programme', 'evidenceFiles': ['synthetic.pdf']}
        request = RequestFactory().post('/', json.dumps(payload), content_type='application/json')
        with patch.object(reflections, 'connections', connections), \
             patch.object(reflections.transaction, 'atomic'), \
             patch.object(reflections, '_reflection_lineage', return_value={}), \
             patch.object(reflections, 'record_submission_row'), \
             patch('learner_api.live_session_access.access_refusal', return_value=None):
            response = unwrap(reflections._submit_reflection)(request)
        return response, cursor, payload

    def test_both_kinds_write_canonical_owner_and_retain_route_and_document(self):
        for kind in ('commercial', 'apprenticeship'):
            response, cursor, payload = self.save(kind)
            self.assertEqual(response.status_code, 201, response.content)
            sql, values = insert_values(cursor)
            self.assertEqual(values['learner_id'], 901)
            self.assertEqual(values['legacy_enrolment_id'], '101')
            self.assertEqual(values['learner_kind'], kind)
            self.assertEqual(values['status'], 'draft')
            saved = json.loads(values['full_submission'])
            for key in ('learnerId', 'learnerName', 'programmeName', 'learningReflection', 'evidenceFiles'):
                self.assertEqual(saved[key], payload[key])
            self.assertNotIn('learner_name = excluded.', sql)
            self.assertIn([kind, 901, 'quiz', 'quiz-7', ''], [c.args[1] for c in cursor.execute.call_args_list])
            self.assertEqual(cursor.execute.call_args_list[0].args[1], [101, kind])

    def test_unresolved_or_ambiguous_owner_cannot_write(self):
        for owners in ((), ((901,), (902,))):
            response, cursor, _ = self.save('commercial', owners)
            self.assertEqual(response.status_code, 409)
            self.assertFalse(any('insert into' in c.args[0].lower() for c in cursor.execute.call_args_list))

    def test_queue_uses_same_canonical_owner_for_lookup_and_insert(self):
        for kind in ('commercial', 'apprenticeship'):
            connections, cursor = self.connection()
            with patch.object(queue, 'connections', connections), \
                 patch.object(queue, '_evidence_filenames', return_value=['synthetic.pdf']), \
                 patch.object(queue, 'record_submission_row'):
                result = queue.queue_for_marking(component_id='C1', kind=kind, learner_id='101',
                    context={'activityType': 'reading', 'actualTimeHours': '1'})
            self.assertEqual(result, 'saved-id')
            _, values = insert_values(cursor)
            self.assertEqual(values['learner_id'], 901)
            self.assertEqual(values['legacy_enrolment_id'], '101')
            self.assertEqual(json.loads(values['evidence_files']), ['synthetic.pdf'])
            self.assertEqual(cursor.execute.call_args_list[1].args[1], [kind, 901, 'reading', 'C1'])

    def test_queue_does_not_write_for_missing_or_ambiguous_owner(self):
        for owners in ((), ((901,), (902,))):
            connections, cursor = self.connection(owners)
            with patch.object(queue, 'connections', connections):
                result = queue.queue_for_marking(component_id='C1', kind='commercial', learner_id='101', context={})
            self.assertIsNone(result)
            self.assertEqual(cursor.execute.call_count, 1)

    def test_canonical_queue_does_not_reopen_accepted_submission(self):
        connections, cursor = self.connection(existing=('accepted-id', 'accepted', None))
        with patch.object(queue, 'connections', connections), patch.object(queue, 'record_submission_row') as audit:
            self.assertEqual(queue.queue_for_marking(component_id='C1', kind='commercial', learner_id='101',
                context={'activityType': 'reading'}), 'accepted-id')
        audit.assert_not_called()
        self.assertEqual(cursor.execute.call_count, 2)

    def test_audit_tuple_and_aliases_are_stable_and_owner_kind_scoped(self):
        self.assertEqual(SUBMISSION_AUDIT_COLUMNS, (
            'id', 'learner_kind', 'learner_id', 'learner_name', 'programme_name',
            'activity_type', 'activity_id', 'activity_title', 'module_title', 'week_title',
            'planned_otjh', 'actual_time_hours', 'quality_score', 'status', 'coach_feedback',
            'reviewed_by', 'reviewed_at', 'submitted_at', 'component_ref'))
        self.assertIn('AS learner_name', SUBMISSION_AUDIT_SQL)
        self.assertIn('AS programme_name', SUBMISSION_AUDIT_SQL)
        self.assertEqual(SUBMISSION_AUDIT_SQL.count('owner.learner_type=learning_reflection_submissions.learner_kind'), 2)

    def test_assignment_daily_limit_reads_canonical_owner_without_mutating_route(self):
        from .assignment_hours import validate_saved_daily_hours
        cursor = MagicMock()
        cursor.fetchall.return_value = []
        payload = {'learnerKind': 'commercial', 'learnerId': '101', 'activityId': 'A1',
                   'monthlyAssignment': {'timeEntries': [{'date': '2026-12-01', 'hours': '1'}]}}
        validate_saved_daily_hours(cursor, payload, owner_id=901)
        self.assertEqual(cursor.execute.call_args.args[1], ['commercial', '901', 'A1', ''])
        self.assertEqual(payload['learnerId'], '101')

    def test_topic_lookup_uses_canonical_owner_and_retains_route_lock(self):
        from .assignment_topics import prepare_topic_save
        cursor = MagicMock()
        cursor.fetchall.return_value = []
        payload = {'learnerKind': 'commercial', 'learnerId': '101', 'activityId': 'A1',
                   'activityType': 'assignment', 'assignmentTopicId': '1'}
        with patch('learner_api.assignment_topics.component_settings', return_value={
                'assignmentTopics': [{'id': '1', 'name': 'Planning', 'question': 'Explain the plan'}]}):
            prepare_topic_save(cursor, payload, owner_id=901)
        self.assertEqual(cursor.execute.call_args.args[1], ['commercial', '901', 'A1'])
        self.assertIn('101', cursor.execute.call_args_list[0].args[1][0])
        self.assertEqual(payload['learnerId'], '101')
