"""Exact cache comparisons remain exhaustive when PostgreSQL changes row order."""
import copy
import unittest

from ksb45_cache_diagnostic import verify_cache_rows


class CacheVerificationTests(unittest.TestCase):
    def setUp(self):
        self.rows=[{'id':i,'learner_id':17,'report_month':f'2026-{i:02}',
            'seconds':3600,'computed_at':'old','summary':{'computed_at':'old',
                'version':3,'complete':True,'valid_until':None,
                'views':{'standard':{'snapshot_digest':'abc'}},
                'totals':{'standard':{'accepted_hours':1.0}}}} for i in (1,2)]

    def test_reordered_complete_rows_match(self):
        verify_cache_rows(list(reversed(self.rows)),self.rows)

    def test_only_computation_timestamp_is_ignored(self):
        changed=copy.deepcopy(self.rows)
        for row in changed:
            row['computed_at']='new'
            row['summary']['computed_at']='new'
        verify_cache_rows(changed,self.rows)

    def test_duplicate_target_or_owner_month_is_rejected(self):
        for field in ('id','report_month'):
            with self.subTest(field=field):
                changed=copy.deepcopy(self.rows)
                changed[1][field]=changed[0][field]
                with self.assertRaisesRegex(RuntimeError,'Duplicate cache'):
                    verify_cache_rows(changed,self.rows)

    def test_missing_or_extra_target_is_rejected(self):
        for actual,expected in ((self.rows[:1],self.rows),(self.rows,self.rows[:1])):
            with self.assertRaisesRegex(RuntimeError,'Canonical cache projection changed'):
                verify_cache_rows(actual,expected)

    def test_changed_owner_month_seconds_or_payload_field_is_rejected(self):
        for field,value in (('learner_id',18),('report_month','2027-01'),('seconds',3601)):
            with self.subTest(field=field):
                changed=copy.deepcopy(self.rows)
                changed[0][field]=value
                with self.assertRaisesRegex(RuntimeError,'Canonical cache projection changed'):
                    verify_cache_rows(changed,self.rows)
        for field,value in (('version',1),('complete',False),('valid_until','2027-01-01'),
                ('views',{}),('totals',{}),('unexpected','new')):
            with self.subTest(field=field):
                changed=copy.deepcopy(self.rows)
                changed[0]['summary'][field]=value
                with self.assertRaisesRegex(RuntimeError,'Canonical cache projection changed'):
                    verify_cache_rows(changed,self.rows)

    def test_missing_field_is_rejected(self):
        changed=copy.deepcopy(self.rows)
        del changed[0]['summary']['valid_until']
        with self.assertRaisesRegex(RuntimeError,'Canonical cache projection changed'):
            verify_cache_rows(changed,self.rows)


if __name__=='__main__':
    unittest.main(verbosity=2)
