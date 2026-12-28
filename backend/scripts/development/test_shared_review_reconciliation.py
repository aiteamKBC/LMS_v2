"""Identity and scope safeguards; no database or external services."""
import unittest
from unittest.mock import patch
import sync_shared_review_statuses as statuses
from sync_shared_review_forms import unique
from compare_shared_reviews import compare


class ReviewReconciliationTests(unittest.TestCase):
    def prepare(self, source_rows, target_rows):
        owners={'p':{'shared':{'id':7},'source-only':{'id':8}},
                'd':{'shared':{'id':9},'dev-only':{'id':7}}}
        with patch.object(statuses.core,'owners',side_effect=lambda db:owners[db]), patch.object(statuses,'records',side_effect=lambda db:source_rows if db=='p' else target_rows):
            return statuses.prepare('p','d')

    def row(self, id, owner, status='Scheduled', **extra):
        return {'id':id,'learner_id':owner,'aptem_review_id':'review-one','review_type':'Progress Review',
                'planned_scheduled_date':'2026-12-01','completed_date':None,'status':status,**extra}

    def test_uuid_mapping_never_updates_same_numeric_id_owned_by_another_learner(self):
        source=self.row(1,7,'Completed')
        unrelated=self.row(2,7)
        intended=self.row(3,9)
        operations,held=self.prepare([source],[unrelated,intended])
        self.assertEqual(held,{})
        self.assertEqual([r['before']['id'] for r in operations],[3])

    def test_source_only_learner_does_not_create_a_review(self):
        operations,held=self.prepare([self.row(1,8,'Completed')],[self.row(3,9)])
        self.assertEqual((operations,held),([],{}))

    def test_different_schedule_requires_separate_date_reconciliation(self):
        operations,held=self.prepare([self.row(1,7,'Completed')],[self.row(3,9,planned_scheduled_date='2027-01-01')])
        self.assertEqual(operations,[])
        self.assertEqual(held,{'different_review_schedule_or_type':1})

    def test_duplicate_semantic_review_identity_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError,'Ambiguous'):
            self.prepare([self.row(1,7),self.row(2,7)],[self.row(3,9)])

    def test_duplicate_form_natural_key_cannot_silently_overwrite_a_row(self):
        with self.assertRaisesRegex(RuntimeError,'Ambiguous'):
            unique([{'id':1,'owner':'same'},{'id':2,'owner':'same'}],lambda r:r['owner'])

    def test_equal_card_counts_do_not_hide_swapped_review_completion(self):
        facts=[{'eventKey':'imported-review:1','source':'mcr','status':'completed','targetDate':'2026-12-01'},
               {'eventKey':'imported-review:2','source':'mcr','status':'scheduled','targetDate':'2026-12-01'}]
        source={'status':'verified','profile_id':7,'summary':{'completed':1,'total':2},'facts':facts}
        dev={**source,'facts':[{**facts[0],'status':'scheduled'},{**facts[1],'status':'completed'}]}
        counts,diff=compare({'student':source},{'student':dev},'2026-12-26')
        self.assertEqual(counts['card_matches'],1)
        self.assertEqual(counts['due_membership_or_completion_differs'],1)
        self.assertIn('student',diff)

    def test_native_profile_id_mapping_does_not_make_a_duplicate_review(self):
        source={'status':'verified','profile_id':7,'summary':{'completed':1,'total':1},
                'facts':[{'eventKey':'review:7:template:1','source':'mcr','status':'completed','targetDate':'2026-12-01'}]}
        dev={**source,'profile_id':9,'facts':[{**source['facts'][0],'eventKey':'review:9:template:1'}]}
        counts,diff=compare({'student':source},{'student':dev},'2026-12-26')
        self.assertEqual(counts['due_membership_and_completion_match'],1)
        self.assertFalse(diff)

    def test_missing_enrolments_are_not_reported_as_matched_zeroes(self):
        counts,diff=compare({'student':{'status':'no_enrolment'}},{'student':{'status':'no_enrolment'}},'2026-12-26')
        self.assertEqual(counts,{'no_enrolment_both':1})
        self.assertFalse(diff)


if __name__=='__main__':unittest.main()
