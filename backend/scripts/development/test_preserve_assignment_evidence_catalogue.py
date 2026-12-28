import copy
import unittest
from unittest.mock import patch

from preserve_assignment_evidence_catalogue import select_candidates, verify_existing, existing_progress_mapping, prepare


class EvidenceCatalogueTests(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(id='A',component_ref='C',section_ref='C',blob_name='one'),
                     dict(id='B',component_ref='C',section_ref='C',blob_name='two'),
                     dict(id='OLD',component_ref='PREVIOUS',section_ref='PREVIOUS',blob_name='old')]

    def test_all_matching_objects_are_kept_without_picking_a_filename_winner(self):
        before = copy.deepcopy(self.rows)
        rows, same = select_candidates(self.rows, 'C', 'C')
        self.assertTrue(same)
        self.assertEqual([r['id'] for r in rows], ['A','B'])
        self.assertEqual(self.rows, before)

    def test_other_context_is_explicit_and_never_rewritten(self):
        rows, same = select_candidates(self.rows, 'UNKNOWN', 'UNKNOWN')
        self.assertFalse(same)
        self.assertEqual(rows, self.rows)
        self.assertEqual(rows[-1]['component_ref'], 'PREVIOUS')

    def test_missing_or_duplicated_source_identities_fail_closed(self):
        for rows in ([], [self.rows[0], self.rows[0]]):
            with self.subTest(rows=rows), self.assertRaises(RuntimeError):
                select_candidates(rows, 'C', 'C')

    def test_null_context_is_not_an_activity_identity_match(self):
        for component in (None, ''):
            rows,same=select_candidates([dict(self.rows[0],component_ref=component,section_ref='OLD')],component,'CURRENT')
            self.assertFalse(same)
            self.assertEqual(rows[0]['section_ref'],'OLD')

    def test_existing_evidence_retains_its_verified_older_ledger(self):
        source = dict(self.rows[0], progress_entry_id=5)
        target = dict(source,learner_profile_id=9,progress_entry_id=25)
        verify_existing(source,target,9,25)
        self.assertEqual(target['progress_entry_id'],25)
        with self.assertRaises(RuntimeError):verify_existing(source,target,9,26)

    def test_same_uuid_cannot_change_owner_blob_or_context(self):
        source = dict(self.rows[0],progress_entry_id=None)
        for field,value in [('learner_profile_id',10),('blob_name','another'),('component_ref','another')]:
            with self.subTest(field=field):
                target = dict(source,learner_profile_id=9);target[field]=value
                with self.assertRaises(RuntimeError):verify_existing(source,target,9,None)

    def test_source_null_progress_must_remain_null(self):
        source = dict(self.rows[0],progress_entry_id=None)
        target = dict(source,learner_profile_id=9)
        verify_existing(source,target,9,None)
        target['progress_entry_id']=42
        with self.assertRaises(RuntimeError):verify_existing(source,target,9,None)
        self.assertIsNone(existing_progress_mapping(None,None,None,'synthetic'))

    def test_historical_ledger_mapping_rejects_another_owner_and_duplicate_matches(self):
        from unittest.mock import MagicMock
        p,d=MagicMock(),MagicMock()
        p.execute.return_value.fetchone.return_value={'uuid':'wrong','record':{}}
        with self.assertRaises(RuntimeError):existing_progress_mapping(p,d,1,'owner')
        source={'id':1,'component_ref':'C','component_type':'assignment','accepted':True}
        p.execute.return_value.fetchone.return_value={'uuid':'owner','record':source}
        d.execute.return_value.fetchall.return_value=[{'record':dict(source,id=20)},{'record':dict(source,id=21)}]
        with self.assertRaises(RuntimeError):existing_progress_mapping(p,d,1,'owner')
        d.execute.return_value.fetchall.return_value=[{'record':dict(source,id=20)}]
        self.assertEqual(existing_progress_mapping(p,d,1,'owner'),20)

    def test_cross_context_metadata_is_not_created_or_reassigned(self):
        from unittest.mock import MagicMock
        source=dict(self.rows[-1],original_filename='evidence.pdf',progress_entry_id=None,
                    size_bytes=20,content_type='application/pdf')
        submission={'evidence_files':['evidence.pdf'],'component_ref':'C','activity_id':'C'}
        p,d=MagicMock(),MagicMock()
        d.execute.return_value.fetchone.return_value=None
        with patch('preserve_assignment_evidence_catalogue.read_catalogue',return_value=[source]):
            with self.assertRaisesRegex(RuntimeError,'Unmapped cross-context'):
                prepare(p,d,submission,'owner',{'id':9},set(source))

    def test_existing_cross_context_identity_remains_under_its_original_activity(self):
        from unittest.mock import MagicMock
        source=dict(self.rows[-1],original_filename='evidence.pdf',progress_entry_id=None,
                    size_bytes=20,content_type='application/pdf')
        target=dict(source,learner_profile_id=9,plan_component_id=101)
        original=copy.deepcopy(target)
        p,d=MagicMock(),MagicMock()
        d.execute.return_value.fetchone.return_value={'record':target}
        with patch('preserve_assignment_evidence_catalogue.read_catalogue',return_value=[source]):
            attachments,_=prepare(p,d,{'evidence_files':['evidence.pdf'],
                'component_ref':'C','activity_id':'C'},'owner',{'id':9},set(source))
        self.assertEqual(target,original)
        self.assertIsNone(attachments[0]['insert'])
        self.assertIsNone(attachments[0]['retained_progress_id'])
        self.assertEqual(attachments[0]['source']['component_ref'],'PREVIOUS')


if __name__ == '__main__':
    unittest.main()
