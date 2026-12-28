import unittest
from final_reconciliation_guard import resolve, validate
from unittest.mock import Mock, patch
from final_reconciliation_guard import verify_dev_guards


class GuardTests(unittest.TestCase):
    def test_existing_attendance_credit_blocks_native_replay(self):
        db=Mock();db.execute.return_value.fetchone.return_value={'exists':1}
        with self.assertRaisesRegex(RuntimeError, 'Attendance or session credit'):
            verify_dev_guards(db,{'operations':[], 'absence_guards':[{'kind':'attendance_credit','owner':1,'component':'c','occurrence':'o'}]})

    def test_closed_scope_blocks_replay(self):
        with patch('preview_month_scoped_hours.protected_scopes',return_value={1}):
            with self.assertRaisesRegex(RuntimeError, 'Reporting month or transfer'):
                verify_dev_guards(Mock(),{'operations':[], 'protected_scopes':[{'key':1,'learner_id':1,'report_month':'2026-12'}]})

    def test_existing_quiz_grade_cannot_be_changed(self):
        with self.assertRaisesRegex(RuntimeError, 'quiz history'):
            validate({'operations':[{'table':'quiz_grades','mode':'update','before':{'id':1},'changes':{'grade':100}}]})

    def test_quiz_answer_cannot_use_progress_identity(self):
        with self.assertRaisesRegex(RuntimeError, 'generated identity'):
            validate({'operations':[{'table':'quiz_answers','mode':'insert','symbol':'$progress:x','data':{'progress_id':1}}]})

    def test_quiz_child_requires_resolved_answer(self):
        with self.assertRaisesRegex(RuntimeError, 'Unresolved'):
            resolve({'quiz_answer_id':'$quiz_answer:x'}, {})

    def test_quiz_child_reuses_exact_inserted_answer(self):
        self.assertEqual(resolve({'quiz_answer_id':'$quiz_answer:x','position':2}, {'$quiz_answer:x':19}), {'quiz_answer_id':19,'position':2})

    def test_extra_revision_cannot_be_reused_after_update(self):
        with self.assertRaisesRegex(RuntimeError, 'advance exactly once'):
            validate({'operations': [{'table': 'extras', 'mode': 'update',
                'before': {'id': 'x', 'version': 0}, 'changes': {'version': 0}}]})

    def test_duration_exception_cannot_cover_another_owner(self):
        manifest = {'duration_exception': {'id': 'x', 'owner': 1, 'source': 's', 'minutes': 3690},
                    'operations': [{'table': 'extras', 'mode': 'insert', 'data': {'id': 'x', 'learner_id': 2, 'source_reflection_id': 's', 'requested_minutes': 3690, 'status': 'pending'}}]}
        with self.assertRaisesRegex(RuntimeError, 'exceeds verified row'):
            validate(manifest)

    def test_duration_exception_does_not_grant_approval(self):
        manifest = {'duration_exception': {'id': 'x', 'owner': 1, 'source': 's', 'minutes': 3690},
                    'operations': [{'table': 'extras', 'mode': 'insert', 'data': {'id': 'x', 'learner_id': 1, 'source_reflection_id': 's', 'requested_minutes': 3690, 'status': 'approved'}}]}
        with self.assertRaisesRegex(RuntimeError, 'exceeds verified row'):
            validate(manifest)

    def test_existing_credit_update_is_forbidden(self):
        with self.assertRaisesRegex(RuntimeError, 'Existing credit'):
            validate({'operations': [{'table': 'progress', 'mode': 'update', 'before': {'id': 1}, 'changes': {'actual_seconds': 9}}]})

    def test_existing_submission_update_is_forbidden(self):
        with self.assertRaisesRegex(RuntimeError, 'Existing submissions'):
            validate({'operations': [{'table': 'submissions', 'mode': 'update'}]})

    def test_ksb_identity_reassignment_is_forbidden(self):
        with self.assertRaisesRegex(RuntimeError, 'allowed fields'):
            validate({'operations': [{'table': 'ksb', 'mode': 'update', 'before': {'progress_id': 1, 'position': 1}, 'changes': {'standard_ksb_id': 2}}]})

    def test_duplicate_ksb_position_is_forbidden(self):
        item = {'table': 'ksb', 'mode': 'insert', 'data': {'progress_id': 1, 'position': 1}}
        with self.assertRaisesRegex(RuntimeError, 'Duplicate'):
            validate({'operations': [item, item]})

    def test_existing_evidence_progress_is_immutable(self):
        with self.assertRaisesRegex(RuntimeError, 'retained'):
            validate({'operations': [{'table': 'evidence', 'mode': 'update', 'before': {'id': 'x', 'progress_entry_id': 8}, 'changes': {'progress_entry_id': 9}}]})

    def test_unresolved_credit_symbol_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'Unresolved'):
            resolve({'progress_entry_id': '$progress:x'}, {})

    def test_symbol_resolution_does_not_rewrite_plain_text(self):
        self.assertEqual(resolve({'id': '$progress:x', 'note': 'preserve text'}, {'$progress:x': 5}), {'id': 5, 'note': 'preserve text'})


if __name__ == '__main__':
    unittest.main()
