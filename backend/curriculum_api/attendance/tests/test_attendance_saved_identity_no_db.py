"""Pure matching regressions: no Django startup, database or Graph requests."""
import copy
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from curriculum_api.attendance_link_policy import apply_reviewed_identities
from curriculum_api.session_results_policy import session_roster

class SavedIdentityTests(unittest.TestCase):
    def setUp(self):
        self.source = {'id':'R1', 'occurrence_id':'O1', 'email':'personal@example.invalid',
                       'display_name':'Example Guest', 'total_attendance_seconds':7090}
        self.rule = {'identity_kind':'email', 'identity_value':'personal@example.invalid',
                     'learner_profile_id':7, 'canonical_email':'old@example.invalid',
                     'active':True, 'revision':3}
        self.roster = {'current@example.invalid':{'name':'Example Learner','learnerProfileId':7}}

    def resolve(self, **kwargs):
        return apply_reviewed_identities([self.source], rules=[self.rule],
            learners=self.roster, **kwargs)[0]

    def test_same_profile_new_email_restores_presence_without_mutating_evidence_or_rule(self):
        original = copy.deepcopy((self.source,self.rule,self.roster))
        row=self.resolve()
        self.assertEqual(row['email'],'current@example.invalid')
        self.assertFalse(row['identityReviewRequired'])
        self.assertEqual(row['identityRule']['canonical_email'],'old@example.invalid')
        attendance=session_roster(set(self.roster),[row],complete=True)[0]
        self.assertEqual((attendance['seconds'],attendance['attendance']),(7090,1))
        self.assertEqual((self.source,self.rule,self.roster),original)

    def test_guest_rule_uses_same_stable_profile(self):
        self.source['email']=''
        self.rule.update(identity_kind='guest_name',identity_value='example guest')
        self.assertEqual(self.resolve()['email'],'current@example.invalid')

    def test_stale_rule_does_not_break_an_exact_current_email_match(self):
        self.source['email'] = 'current@example.invalid'
        self.rule['identity_value'] = self.source['email']
        row = self.resolve()
        self.assertEqual(row['email'], self.source['email'])
        self.assertFalse(row['identityReviewRequired'])

    def test_legacy_alias_with_profile_follows_the_current_email(self):
        row = apply_reviewed_identities([self.source], aliases=[{
            'alias_email': self.source['email'], 'learner_profile_id': 7,
            'canonical_email': 'old@example.invalid'}], learners=self.roster)[0]
        self.assertEqual(row['email'], 'current@example.invalid')
        self.assertFalse(row['identityReviewRequired'])

    def test_profile_id_string_and_integer_are_the_same_identity(self):
        self.rule['learner_profile_id']='7'
        self.assertEqual(self.resolve()['email'],'current@example.invalid')

    def test_absent_profile_requires_review_without_guessing_same_name(self):
        self.roster={'other@example.invalid':{'name':'Example Guest','learnerProfileId':8}}
        row=self.resolve()
        self.assertTrue(row['identityReviewRequired'])
        self.assertEqual(row['email'],self.source['email'])
        self.assertEqual(row['identityRule']['learner_profile_id'],7)

    def test_old_email_reassigned_to_another_learner_does_not_receive_attendance(self):
        self.roster['old@example.invalid']={'name':'Other Learner','learnerProfileId':8}
        row=self.resolve()
        self.assertEqual(row['email'],'current@example.invalid')
        people={r['email']:r for r in session_roster(set(self.roster),[row],complete=True)}
        self.assertEqual(people['old@example.invalid']['seconds'],0)

    def test_two_roster_emails_for_one_profile_require_review(self):
        self.roster['second@example.invalid']={'name':'Example Learner','learnerProfileId':7}
        self.assertTrue(self.resolve()['identityReviewRequired'])

    def test_revoked_rule_is_not_reactivated(self):
        self.rule['active']=False
        row=self.resolve()
        self.assertEqual(row['email'],self.source['email'])
        self.assertFalse(row['identityRule']['active'])

    def test_duplicate_guest_names_still_require_review(self):
        self.source['email']=''
        self.rule.update(identity_kind='guest_name',identity_value='example guest')
        rows=apply_reviewed_identities([self.source,{**self.source,'id':'R2'}],
            rules=[self.rule],learners=self.roster)
        self.assertTrue(all(row['identityReviewRequired'] for row in rows))

    def test_legacy_link_with_profile_resolves_email_change(self):
        self.source['email']=''
        row=apply_reviewed_identities([self.source],legacy_links=[{
            'occurrence_id':'O1','attendance_row_id':'R1','learner_profile_id':7,
            'canonical_email':'old@example.invalid'}],learners=self.roster)[0]
        self.assertEqual(row['email'],'current@example.invalid')

    def test_legacy_alias_without_profile_does_not_guess_email_change(self):
        row=apply_reviewed_identities([self.source],aliases=[{
            'alias_email':self.source['email'],'canonical_email':'old@example.invalid'}],
            learners=self.roster)[0]
        self.assertTrue(row['identityReviewRequired'])

    def test_no_roster_preserves_existing_legacy_contract(self):
        row=apply_reviewed_identities([self.source],rules=[self.rule])[0]
        self.assertEqual(row['email'],'old@example.invalid')

    def test_empty_module_roster_never_takes_learner_from_another_module(self):
        self.roster={}
        self.assertTrue(self.resolve()['identityReviewRequired'])

if __name__=='__main__':
    unittest.main()
