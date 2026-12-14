"""No database, application imports, or external services."""
import ast
import json
import uuid
import unittest
from contextlib import nullcontext
from collections import defaultdict
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from django.conf import settings
from django.http import JsonResponse
from .assignment_attempts import HISTORY_KEY, attempt_document, preserve_attempts, submission_attempts

if not settings.configured:
    settings.configure(DEFAULT_CHARSET='utf-8')


class AttemptHistoryTests(unittest.TestCase):
    def test_each_attempt_reports_its_own_saved_hours_without_changing_history(self):
        old = {'assignmentAnswer': 'Original answer', 'actualTimeHours': '0.5', 'plannedOtjh': '2'}
        new = {'assignmentAnswer': 'Revised answer', 'actualTimeHours': '1.25', 'plannedOtjh': '2'}
        preserve_attempts(new, old, 'rejected')
        before = json.dumps(new, sort_keys=True)
        rows = submission_attempts(new, 'accepted')
        self.assertEqual([row['actualTimeHours'] for row in rows], ['0.5', '1.25'])
        self.assertEqual(json.dumps(new, sort_keys=True), before)
        new['actualTimeHours'] = '4'
        self.assertEqual([row['actualTimeHours'] for row in submission_attempts(new, 'draft')], ['0.5'])

    def test_missing_hours_do_not_fall_back_to_planned_hours(self):
        row = submission_attempts({'plannedOtjh': '8'}, 'accepted')[0]
        self.assertIsNone(row['actualTimeHours'])
        for value in ('0', 0, '10:32', '01:30:00', None):
            with self.subTest(value=value):
                row = submission_attempts({'actualTimeHours': value}, 'accepted')[0]
                self.assertEqual(row['actualTimeHours'], value)

    def test_coach_marking_response_keeps_actual_hours_for_each_attempt(self):
        source = Path(__file__).parents[1] / 'coach_api' / 'views.py'
        # views.py is a facade; serialize_marking_submission lives in its marking module.
        source = source.parent / 'marking' / 'application' / 'serializers.py'
        node = next(n for n in ast.parse(source.read_text(encoding='utf-8')).body
                    if isinstance(n, ast.FunctionDef) and n.name == 'serialize_marking_submission')
        scope = {'parse_json_value': lambda value, default: value or default, 'MARKING_OVERDUE_DAYS': 7}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), 'exec'), scope)
        stored = {'actualTimeHours': '1', 'assignmentAnswer': 'Revised work'}
        preserve_attempts(stored, {'actualTimeHours': '0.5', 'assignmentAnswer': 'Original work'}, 'rejected')
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                row = defaultdict(lambda: None, learner_id='101', learner_kind=kind,
                                  learner_name='Example Learner', activity_type='assignment',
                                  status='accepted', full_submission=stored, actual_time_hours='1', planned_otjh='2')
                result = scope['serialize_marking_submission'](row, now=date(2026, 10, 1))
                self.assertEqual([attempt['actualTimeHours'] for attempt in result['submissionAttempts']], ['0.5', '1'])
                self.assertEqual(result['actualTimeHours'], '1')
                self.assertEqual(result['plannedOtjh'], '2')

    def test_status_list_counts_submitted_attempts_but_not_draft_saves(self):
        source = Path(__file__).with_name('reflection_submissions.py')
        tree = ast.parse(source.read_text(encoding='utf-8'))
        nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name in ('_text', '_error', 'get_reflection_submission')]
        for node in nodes:
            node.decorator_list = []
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [
            ('assignment', 'new-draft', 'draft', None),
            ('assignment', 'rejected', 'rejected', []),
            ('assignment', 'revision-draft', 'draft', [{'status': 'rejected'}]),
            ('assignment', 'resubmitted', 'submitted_for_tutor_review', json.dumps([{'status': 'rejected'}])),
            ('assignment', 'accepted', 'accepted', [{'status': 'rejected'}]),
            ('reading', 'reading-1', 'accepted', None),
        ]
        identity = MagicMock(return_value=['profile-90'])
        scope = dict(__package__='learner_api', json=json, JsonResponse=JsonResponse,
                     _learner_profile_ids_for_source=identity, VALID_KINDS={'commercial', 'apprenticeship'},
                     connections={'enrolment': connection}, DatabaseError=RuntimeError)
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), 'exec'), scope)
        for kind in ('commercial', 'apprenticeship'):
            with self.subTest(kind=kind):
                request = SimpleNamespace(GET={'learnerKind': kind, 'learnerId': 'learner-1'})
                response = scope['get_reflection_submission'](request)
                self.assertEqual(response.status_code, 200)
                rows = json.loads(response.content)['statuses']
                self.assertEqual([row['submissionCount'] for row in rows[:5]], [0, 1, 1, 2, 2])
                self.assertNotIn('submissionCount', rows[5])
                identity.assert_called_with(cursor, 'learner-1', kind)
                self.assertEqual(cursor.execute.call_args.args[1], [kind, 'profile-90'])

    def test_rejected_then_pending_then_accepted_keep_two_distinct_answers(self):
        old = {'assignmentAnswer': 'Original answer'}
        new = {'assignmentAnswer': 'Revised answer'}
        preserve_attempts(new, old, 'rejected', '2026-09-01', 'Add evidence', 'Coach', '2026-09-02')
        pending = submission_attempts(new, 'submitted_for_tutor_review', '2026-09-03')
        self.assertEqual([a['status'] for a in pending], ['rejected', 'submitted_for_tutor_review'])
        accepted = submission_attempts(new, 'accepted', '2026-09-03', 'Well done', 'Coach', '2026-09-04')
        self.assertEqual([a['status'] for a in accepted], ['rejected', 'accepted'])
        self.assertEqual([a['answer'] for a in accepted], ['Original answer', 'Revised answer'])
        self.assertEqual([a['coachFeedback'] for a in accepted], ['Add evidence', 'Well done'])

    def test_file_answer_appears_in_attempt_history_without_falling_back_to_learning(self):
        stored = {'assignmentAnswer': '', 'learningReflection': 'A learning summary',
                  'monthlyAssignment': {'answerFile': {'id': 'file-1', 'name': 'Work.pdf'}}}
        attempts = submission_attempts(stored, 'submitted_for_tutor_review')
        self.assertEqual(attempts[0]['answer'], 'Uploaded assignment answer: Work.pdf')

    def test_repeated_draft_saves_do_not_create_attempts_or_trust_client_history(self):
        stored = {'assignmentAnswer': 'First'}
        draft = {'assignmentAnswer': 'Second', HISTORY_KEY: [{'status': 'accepted'}]}
        preserve_attempts(draft, stored, 'rejected')
        for _ in range(4):
            incoming = {'assignmentAnswer': 'Editing', HISTORY_KEY: [], 'submissionAttempts': ['forged']}
            preserve_attempts(incoming, draft, 'draft')
            draft = incoming
        self.assertEqual(len(submission_attempts(draft, 'draft')), 1)
        self.assertEqual(draft[HISTORY_KEY][0]['content']['assignmentAnswer'], 'First')
        self.assertNotIn('submissionAttempts', draft)

    def test_first_draft_is_not_a_submission(self):
        draft = {'assignmentAnswer': 'In progress'}
        preserve_attempts(draft, {})
        self.assertEqual(submission_attempts(draft, 'draft'), [])

    def test_snapshots_do_not_nest_history_or_change_on_later_edits(self):
        draft = {'assignmentAnswer': 'Second'}
        preserve_attempts(draft, {'assignmentAnswer': 'First'}, 'rejected')
        third = {'assignmentAnswer': 'Third'}
        preserve_attempts(third, draft, 'rejected')
        draft[HISTORY_KEY][0]['content']['assignmentAnswer'] = 'Modified elsewhere'
        self.assertEqual(third[HISTORY_KEY][0]['content']['assignmentAnswer'], 'First')
        self.assertNotIn(HISTORY_KEY, third[HISTORY_KEY][1]['content'])


class SaveBoundaryTests(unittest.TestCase):
    def test_actual_draft_handler_archives_review_before_overwriting_row(self):
        # Compile the real handler without importing its auth/database modules.
        source = Path(__file__).with_name('reflection_submissions.py')
        wanted = {'_submit_reflection', '_error', '_text', '_dict', '_list', '_activity_title'}
        nodes = [n for n in ast.parse(source.read_text(encoding='utf-8')).body if isinstance(n, ast.FunctionDef) and n.name in wanted]
        for node in nodes:
            node.decorator_list = []
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        old = {'assignmentAnswer': 'Rejected answer'}
        from .submission_audit import SUBMISSION_AUDIT_SQL, SUBMISSION_AUDIT_COLUMNS
        audited_row = ('submission-1',) + (None,) * (len(SUBMISSION_AUDIT_COLUMNS) - 1)
        cursor.fetchone.side_effect = [('rejected', old, 'Please revise', 'Coach', None, None, 'submission-1'), audited_row]
        audit = MagicMock()
        scope = dict(__package__='learner_api', json=json, uuid=uuid, date=date, JsonResponse=JsonResponse,
                     SUBMISSION_AUDIT_SQL=SUBMISSION_AUDIT_SQL, record_submission_row=audit,
                     VALID_KINDS={'commercial', 'apprenticeship'}, connections={'enrolment': connection},
                     transaction=SimpleNamespace(atomic=lambda **_: nullcontext()), DatabaseError=RuntimeError,
                     _reflection_lineage=lambda *_: {}, _learner_profile_ids_for_source=lambda *_: [901],
                     preserve_attempts=preserve_attempts, submission_attempts=submission_attempts)
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), 'exec'), scope)
        request = SimpleNamespace(method='POST', body=json.dumps({'learnerKind': 'commercial', 'learnerId': '1', 'activityType': 'assignment', 'activityId': 'A1', 'submissionMode': 'draft', 'assignmentAnswer': 'New answer', HISTORY_KEY: []}).encode())
        with patch('learner_api.live_session_access.access_refusal', return_value=None) as access:
            response = scope['_submit_reflection'](request)
        access.assert_called_once_with('commercial', '1', 'A1')
        audit.assert_called_once_with(audited_row)
        self.assertEqual(response.status_code, 201)
        attempts = json.loads(response.content)['submissionAttempts']
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]['answer'], 'Rejected answer')
        self.assertEqual(attempts[0]['coachFeedback'], 'Please revise')
        sql, values = cursor.execute.call_args.args
        self.assertIn('coach_feedback = CASE', sql)
        documents = [json.loads(v) for v in values if isinstance(v, str) and v.startswith('{')]
        saved = next(v for v in documents if HISTORY_KEY in v)
        self.assertEqual(saved['assignmentAnswer'], 'New answer')
        self.assertEqual(saved[HISTORY_KEY][0]['content'], old)


class AttemptReportTests(unittest.TestCase):
    def test_report_selects_archived_answer_feedback_and_dates_not_latest_draft(self):
        old = {'assignmentAnswer': 'Original', 'monthlyAssignment': {'evidence': [{'id': 'old-file'}]}}
        new = {'assignmentAnswer': 'Revised'}
        preserve_attempts(new, old, 'rejected', '2026-09-01', 'Old feedback', 'Old coach', '2026-09-02')
        report = attempt_document(new, 1, 'draft')
        self.assertEqual(report['assignmentAnswer'], 'Original')
        self.assertEqual(report['coachFeedback'], 'Old feedback')
        self.assertEqual(report['submittedAt'], '2026-09-01')
        self.assertEqual(report['reviewedAt'], '2026-09-02')
        self.assertEqual(report['monthlyAssignment']['evidence'], [{'id': 'old-file'}])
        with self.assertRaises(ValueError):
            attempt_document(new, 2, 'draft')
        latest = attempt_document(new, 2, 'accepted', '2026-09-03', 'New feedback', 'New coach', '2026-09-04')
        self.assertEqual(latest['assignmentAnswer'], 'Revised')
        self.assertEqual(latest['coachFeedback'], 'New feedback')
        self.assertNotIn(HISTORY_KEY, latest)

    def test_invalid_attempt_does_not_fall_back_to_latest(self):
        for number in (0, -1, 2):
            with self.subTest(number=number), self.assertRaises(ValueError):
                attempt_document({'assignmentAnswer': 'Latest'}, number, 'accepted')


    def test_attempt_endpoint_uses_owner_scoped_row_for_both_learner_types(self):
        source = Path(__file__).with_name('reflection_submissions.py')
        nodes = [node for node in ast.parse(source.read_text(encoding='utf-8')).body
                 if isinstance(node, ast.FunctionDef) and node.name in ('_text', '_error', 'get_reflection_submission')]
        for node in nodes:
            node.decorator_list = []
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        stored = {'assignmentAnswer': 'Current draft'}
        preserve_attempts(stored, {'assignmentAnswer': 'Archived answer'}, 'rejected', '2026-09-01', 'Archived feedback')
        cursor.fetchone.return_value = ('record-1', 'draft', json.dumps(stored), None, None, None, None)
        identity = MagicMock(return_value=['profile-90'])
        scope = dict(__package__='learner_api', json=json, JsonResponse=JsonResponse,
                     _learner_profile_ids_for_source=identity,
                     VALID_KINDS={'commercial', 'apprenticeship'}, connections={'enrolment': connection}, DatabaseError=RuntimeError)
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), 'exec'), scope)
        for kind in ('commercial', 'apprenticeship'):
            query = {'learnerKind': kind, 'learnerId': '101', 'activityType': 'assignment', 'activityId': 'A1', 'attempt': '1'}
            response = scope['get_reflection_submission'](SimpleNamespace(GET=query))
            self.assertEqual(response.status_code, 200)
            result = json.loads(response.content)['submission']
            self.assertEqual(result['assignmentAnswer'], 'Archived answer')
            self.assertEqual(result['coachFeedback'], 'Archived feedback')
            identity.assert_called_with(cursor, '101', kind)
            self.assertEqual(cursor.execute.call_args.args[1], [kind, 'profile-90', 'assignment', 'A1', None, ''])
            for attempt in ('0', '2', '-1', 'invalid'):
                response = scope['get_reflection_submission'](SimpleNamespace(GET={**query, 'attempt': attempt}))
                self.assertEqual(response.status_code, 404)
            # Ambiguous identity must stop before querying another learner's work.
            identity.return_value = ['profile-90', 'profile-91']
            cursor.reset_mock()
            response = scope['get_reflection_submission'](SimpleNamespace(GET=query))
            self.assertEqual(response.status_code, 409)
            cursor.execute.assert_not_called()
            identity.return_value = ['profile-90']
