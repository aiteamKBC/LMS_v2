import copy
import unittest

from restore_authoritative_assignment_drafts import validate_draft


class AuthoritativeDraftGuards(unittest.TestCase):
    def setUp(self):
        self.before={'uuid':'synthetic-owner','row':{
            'id':'synthetic-draft','status':'draft','activity_type':'assignment',
            'learner_kind':'commercial','component_ref':'synthetic-component','activity_id':'synthetic-component',
            'assignment_topic_id':'topic-1','planned_otjh':'2','submitted_at':'2026-12-01T10:00:00+00:00',
            'progress_entry_id':None,'reviewed_at':None,'reviewed_by':None,
            'full_submission':{'assignmentAnswer':'Earlier synthetic answer','assignmentAttemptHistory':[]},
        }}
        self.source=copy.deepcopy(self.before)
        self.source['row']['submitted_at']='2026-12-02T10:00:00+00:00'
        self.source['row']['full_submission']['assignmentAnswer']='Newer authoritative synthetic answer'

    def test_newer_current_draft_is_eligible_without_mutating_preimage(self):
        original=copy.deepcopy(self.before)
        validate_draft(self.source,self.before)
        self.assertEqual(self.before,original)

    def test_another_learner_is_rejected(self):
        self.source['uuid']='another-owner'
        with self.assertRaises(RuntimeError):validate_draft(self.source,self.before)

    def test_accepted_reviewed_and_linked_work_are_rejected(self):
        for key,value in [('status','accepted'),('reviewed_by','synthetic-reviewer'),('progress_entry_id',10)]:
            with self.subTest(key=key):
                changed=copy.deepcopy(self.before);changed['row'][key]=value
                with self.assertRaises(RuntimeError):validate_draft(self.source,changed)

    def test_older_source_is_rejected(self):
        self.source['row']['submitted_at']='2026-11-01T10:00:00+00:00'
        with self.assertRaises(RuntimeError):validate_draft(self.source,self.before)

    def test_other_assignment_topic_or_planned_hours_are_rejected(self):
        for key in ('component_ref','assignment_topic_id','planned_otjh'):
            with self.subTest(key=key):
                changed=copy.deepcopy(self.source);changed['row'][key]='different'
                with self.assertRaises(RuntimeError):validate_draft(changed,self.before)

    def test_historical_attempt_is_not_a_current_draft_repair(self):
        self.source['row']['full_submission']['assignmentAttemptHistory']=[{'status':'rejected'}]
        with self.assertRaises(RuntimeError):validate_draft(self.source,self.before)


if __name__=='__main__':unittest.main()
