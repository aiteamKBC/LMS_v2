import copy
import unittest
from assignment_attempt_lineage import validate_history


class AttemptHistoryTests(unittest.TestCase):
    def setUp(self):
        self.old = {'uuid':'synthetic','row':dict(id='S',activity_type='assignment',activity_id='A',component_ref='A',
            assignment_topic_id='T',learner_kind='commercial',status='accepted',progress_entry_id=10,
            submitted_at='2026-11-01T10:00:00+00:00',reviewed_at='2026-11-02T10:00:00+00:00',full_submission={'answer':'original'})}
        self.new = copy.deepcopy(self.old)
        self.new['row'].update(status='draft',progress_entry_id=None,reviewed_at=None,reviewed_by=None,
            submitted_at='2026-12-01T10:00:00+00:00',full_submission={'answer':'revision','assignmentAttemptHistory':[
                dict(content={'answer':'original'},submittedAt='2026-11-01T10:00:00Z',reviewedAt='2026-11-03T10:00:00+00:00',status='rejected')]})

    def test_complete_history_proves_later_draft(self):
        self.assertEqual(validate_history(self.new,self.old)['content'], {'answer':'original'})

    def test_partial_or_different_content_is_not_a_lineage_proof(self):
        self.new['row']['full_submission']['assignmentAttemptHistory'][0]['content'] = {}
        with self.assertRaises(RuntimeError): validate_history(self.new,self.old)

    def test_duplicate_history_is_ambiguous(self):
        self.new['row']['full_submission']['assignmentAttemptHistory'] *= 2
        with self.assertRaises(RuntimeError): validate_history(self.new,self.old)

    def test_foreign_owner_is_rejected(self):
        self.new['uuid'] = 'another'
        with self.assertRaises(RuntimeError): validate_history(self.new,self.old)

    def test_accepted_latest_attempt_requires_its_own_later_review(self):
        self.new['row']['status'] = 'accepted'
        with self.assertRaises(RuntimeError): validate_history(self.new,self.old)
        self.new['row'].update(progress_entry_id=20,reviewed_at='2026-12-02T10:00:00+00:00')
        self.assertTrue(validate_history(self.new,self.old))
