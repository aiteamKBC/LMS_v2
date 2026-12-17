"""Offline regressions: synthetic evidence, no Django startup, database or network."""
import json
import sqlite3
import sys
import types
import unittest
from unittest.mock import Mock, patch

if __package__:
    from . import test_session_results_no_db as base
else:
    import test_session_results_no_db as base
from curriculum_api.attendance_link_policy import apply_reviewed_identities, link_specs, unmatched_roster, attendance_bot
from curriculum_api.session_results_policy import session_roster


def record(row='R1', guest='G1', name='Example Guest', occurrence='O'):
    return {'id': row, 'occurrence_id': occurrence, 'email': '', 'display_name': name,
            'role': 'attendee', 'raw_data': {'identity': {'id': guest, 'displayName': name}},
            'intervals': [], 'total_attendance_seconds': 600}


def rule(**changes):
    return {'module_catalogue_id': 'M', 'identity_kind': 'guest_name', 'identity_value': 'example guest',
            'canonical_email': 'a@example.invalid', 'learner_profile_id': 7,
            'display_name': 'Example Guest', 'revision': 1, 'active': True, **changes}


class ReviewedEvidenceTests(unittest.TestCase):
    def test_guest_rule_matches_future_occurrence_even_when_guest_id_changes(self):
        raw = record(guest='NEW-GUEST', occurrence='NEXT')
        mapped = apply_reviewed_identities([raw], rules=[rule()])
        self.assertEqual(mapped[0]['email'], 'a@example.invalid')
        self.assertEqual(raw['email'], '')

    def test_correction_moves_duration_from_old_learner_to_new_learner(self):
        mapped = apply_reviewed_identities([record()], rules=[rule(canonical_email='b@example.invalid', learner_profile_id=8)])
        roster = {row['email']: row for row in session_roster({'a@example.invalid', 'b@example.invalid'}, mapped, complete=True)}
        self.assertEqual((roster['a@example.invalid']['status'], roster['a@example.invalid']['seconds']), ('absent', 0))
        self.assertEqual((roster['b@example.invalid']['status'], roster['b@example.invalid']['seconds']), ('present', 600))

    def test_duplicate_names_block_module_rule_and_remain_separate(self):
        rows = [record(), record('R2', 'G2')]
        mapped = apply_reviewed_identities(rows, rules=[rule()])
        self.assertTrue(all(row['identityReviewRequired'] and not row['email'] for row in mapped))
        unmatched = unmatched_roster(mapped, complete=True)
        self.assertEqual(len(unmatched), 2)
        self.assertTrue(all(row['identityAmbiguous'] for row in unmatched))
        with self.assertRaises(ValueError):
            link_specs(rows, rows)
        self.assertEqual(link_specs(rows[:1], rows), [('record', 'O:R1')])

    def test_explicit_collision_review_counts_only_selected_participant(self):
        rows = [record(), record('R2', 'G2')]
        mapped = apply_reviewed_identities(rows, rules=[rule(), rule(identity_kind='record', identity_value='O:R2', canonical_email='b@example.invalid')])
        self.assertTrue(mapped[0]['identityReviewRequired'])
        self.assertEqual(mapped[1]['email'], 'b@example.invalid')

    def test_reconnects_with_same_identity_are_not_treated_as_two_people(self):
        rows = [record(), record('R2', 'G1')]
        self.assertEqual(link_specs(rows, rows), [('guest_name', 'example guest')])
        mapped = apply_reviewed_identities(rows, rules=[rule()])
        self.assertEqual(session_roster({'a@example.invalid'}, mapped, complete=True)[0]['seconds'], 600)

    def test_unknown_ids_do_not_silently_merge_same_name_rows(self):
        rows = [record(guest=''), record('R2', '')]
        self.assertTrue(all(row['identityReviewRequired'] for row in apply_reviewed_identities(rows, rules=[rule()])))

    def test_revoke_blocks_legacy_row_and_name_fallback(self):
        legacy = [{'occurrence_id': 'O', 'attendance_row_id': 'R1', 'canonical_email': 'a@example.invalid', 'learner_profile_id': 7}]
        mapped = apply_reviewed_identities([record()], legacy_links=legacy, rules=[rule(active=False)])
        self.assertEqual(mapped[0]['email'], '')
        self.assertTrue(mapped[0]['identityReviewRequired'])

    def test_revoke_email_alias_blocks_older_alias(self):
        row = {**record(), 'email': 'guest@example.invalid'}
        old = [{'alias_email': row['email'], 'canonical_email': 'a@example.invalid', 'learner_profile_id': 7}]
        mapped = apply_reviewed_identities([row], aliases=old, rules=[rule(identity_kind='email', identity_value=row['email'], active=False)])
        self.assertEqual(mapped[0]['email'], row['email'])
        self.assertFalse(mapped[0]['identityReviewRequired'])

    def test_no_rules_from_other_module_are_inferred(self):
        self.assertEqual(apply_reviewed_identities([record()])[0]['email'], '')

    def test_different_names_are_never_fuzzy_matched(self):
        self.assertEqual(apply_reviewed_identities([record(name='Example Other')], rules=[rule()])[0]['email'], '')

    def test_guest_short_visit_remains_absent(self):
        mapped = apply_reviewed_identities([{**record(), 'total_attendance_seconds': 38}], rules=[rule()])
        self.assertEqual(session_roster({'a@example.invalid'}, mapped, complete=True)[0]['status'], 'absent')

    def test_incomplete_report_remains_pending(self):
        mapped = apply_reviewed_identities([record()], rules=[rule()])
        self.assertEqual(session_roster({'a@example.invalid'}, mapped, complete=False)[0]['status'], 'pending')


class AutomaticNameTests(unittest.TestCase):
    learners = {'a@example.invalid': {'name': 'Example Guest', 'learnerProfileId': 7}}

    def test_first_visit_matches_unique_full_name_without_saving_or_changing_evidence(self):
        raw = record(name='  EXAMPLE   Guest (Guest) ')
        mapped = apply_reviewed_identities([raw], learners=self.learners)[0]
        self.assertEqual(mapped['email'], 'a@example.invalid')
        self.assertTrue(mapped['identityRule']['automatic'])
        self.assertEqual(mapped['identityRule']['revision'], 0)
        self.assertEqual(raw['email'], '')

    def test_unique_parts_match_even_when_full_names_are_reordered(self):
        # Approved rule: any informative part may match a unique learner.
        for name, expected in [('Example G', 'a@example.invalid'), ('Example', 'a@example.invalid'),
                               ('Guest Example', 'a@example.invalid'), ('Example Guets', 'a@example.invalid')]:
            with self.subTest(name=name):
                mapped = apply_reviewed_identities([record(name=name)], learners=self.learners)[0]
                self.assertEqual(mapped['email'], expected)
                if expected:
                    self.assertTrue(mapped['identityRule']['automatic'])

    def test_duplicate_learner_names_require_review(self):
        learners = {**self.learners, 'b@example.invalid': {'name': 'Example Guest', 'learnerProfileId': 8}}
        mapped = apply_reviewed_identities([record()], learners=learners)[0]
        self.assertEqual(mapped['email'], '')
        self.assertTrue(mapped['identityReviewRequired'])
        self.assertTrue(mapped['identityAmbiguous'])

    def test_different_participants_with_one_name_do_not_auto_match(self):
        mapped = apply_reviewed_identities([record(), record('R2', 'G2')], learners=self.learners)
        self.assertTrue(all(not row['email'] and row['identityReviewRequired'] for row in mapped))

    def test_signed_in_participant_with_same_name_blocks_guest_guess(self):
        rows = [record(), {**record('R2', 'G2'), 'email': 'a@example.invalid'}]
        mapped = apply_reviewed_identities(rows, learners=self.learners)
        self.assertTrue(mapped[0]['identityReviewRequired'])
        self.assertEqual(mapped[1]['email'], 'a@example.invalid')

    def test_manual_choice_and_revocation_override_name_match(self):
        learners = {**self.learners, 'b@example.invalid': {'name': 'Learner B', 'learnerProfileId': 8}}
        mapped = apply_reviewed_identities([record()], learners=learners,
            rules=[rule(canonical_email='b@example.invalid', learner_profile_id=8)])[0]
        self.assertEqual(mapped['email'], 'b@example.invalid')
        revoked = apply_reviewed_identities([record()], learners=self.learners, rules=[rule(active=False)])[0]
        self.assertEqual(revoked['email'], '')
        self.assertTrue(revoked['identityReviewRequired'])

    def test_organizers_remain_protected_but_presenter_and_other_email_can_match(self):
        for role in ['organizer', 'coorganizer']:
            mapped = apply_reviewed_identities([{**record(), 'role': role}], learners=self.learners)[0]
            self.assertEqual(mapped['email'], '')
        mapped = apply_reviewed_identities([{**record(), 'email': 'other@example.invalid'}], learners=self.learners)[0]
        self.assertEqual(mapped['email'], 'a@example.invalid')
        mapped = apply_reviewed_identities([{**record(), 'role': 'presenter'}], learners=self.learners)[0]
        self.assertEqual(mapped['email'], 'a@example.invalid')

    def test_auto_matching_preserves_duration_threshold_and_pending_report(self):
        for seconds, complete, expected in [(180, True, 'absent'), (181, True, 'present'), (600, False, 'pending')]:
            mapped = apply_reviewed_identities([{**record(), 'total_attendance_seconds': seconds}], learners=self.learners)
            roster = session_roster(set(self.learners), mapped, complete=complete)
            self.assertEqual(roster[0]['status'], expected)


class ShortNameMatchingTests(unittest.TestCase):
    learners = {
        'e.morgan42@example.invalid': {'name': 'Eva Morgan', 'learnerProfileId': 7},
        'noah.patel@example.invalid': {'name': 'Noah Patel', 'learnerProfileId': 8},
    }

    def test_first_second_and_abbreviated_names_and_email_local_part(self):
        for name in ['eva (Unverified)', 'MORGAN', 'Eva M.', 'E. Morgan',
                     'e.morgan42', 'emorgan', 'e_morgan', 'Eva Morgna', 'emogran']:
            with self.subTest(name=name):
                raw = record(name=name)
                mapped = apply_reviewed_identities([raw], learners=self.learners)[0]
                self.assertEqual(mapped['email'], 'e.morgan42@example.invalid')
                self.assertTrue(mapped['identityRule']['automatic'])
                self.assertEqual(raw['email'], '')
                self.assertEqual(raw['display_name'], name)
                roster = session_roster(set(self.learners), [mapped], complete=True)
                self.assertEqual({row['email']: row['status'] for row in roster},
                                 {'e.morgan42@example.invalid': 'present', 'noah.patel@example.invalid': 'absent'})

    def test_typo_is_bounded_and_requires_an_informative_name(self):
        for name in ['E M', 'E', 'eve', 'Ev', 'mrogn', 'Unknown Visitor', 'example.invalid']:
            with self.subTest(name=name):
                mapped = apply_reviewed_identities([record(name=name)], learners=self.learners)[0]
                self.assertEqual(mapped['email'], '')

    def test_first_second_local_part_and_typo_collisions_require_review(self):
        for name, other_email, other_name in [
            ('eva', 'other@example.invalid', 'Eva Patel'),
            ('morgan', 'other@example.invalid', 'Noah Morgan'),
            ('emorgan', 'emorgan99@example.invalid', 'Other Learner'),
            ('eva', 'eva99@example.invalid', 'Other Learner'),
            ('morgin', 'other@example.invalid', 'Noah Morgen'),
        ]:
            with self.subTest(name=name, other_name=other_name):
                learners = {**self.learners, other_email: {'name': other_name, 'learnerProfileId': 9}}
                mapped = apply_reviewed_identities([record(name=name)], learners=learners)[0]
                self.assertEqual(mapped['email'], '')
                self.assertTrue(mapped['identityAmbiguous'])
                self.assertTrue(mapped['identityReviewRequired'])

    def test_exact_full_name_has_priority_over_partial_or_typo_candidates(self):
        learners = {**self.learners, 'other@example.invalid': {'name': 'Eva Morgen', 'learnerProfileId': 9}}
        mapped = apply_reviewed_identities([record(name='Eva Morgan')], learners=learners)[0]
        self.assertEqual(mapped['email'], 'e.morgan42@example.invalid')

    def test_explicit_review_and_revocation_override_short_name_match(self):
        for active in [True, False]:
            with self.subTest(active=active):
                mapped = apply_reviewed_identities([record(name='eva')], learners=self.learners,
                    rules=[rule(identity_value='eva', active=active,
                                canonical_email='noah.patel@example.invalid', learner_profile_id=8)])[0]
                self.assertEqual(mapped['email'], 'noah.patel@example.invalid' if active else '')
                self.assertEqual(mapped['identityReviewRequired'], not active)

    def test_different_participants_cannot_claim_one_learner_via_short_names(self):
        for other in [record('R2', 'G2', 'Morgan'),
                      {**record('R2', 'G2', 'Different Name'), 'email': 'e.morgan42@example.invalid'},
                      record('R2', 'G2', 'Eva Morgan')]:
            with self.subTest(other=other['display_name']):
                mapped = apply_reviewed_identities([record(name='Eva'), other], learners=self.learners)
                self.assertEqual(mapped[0]['email'], '')
                self.assertTrue(mapped[0]['identityReviewRequired'])
                self.assertTrue(mapped[0]['identityAmbiguous'])
                if other['display_name'] != 'Morgan':
                    self.assertEqual(mapped[1]['email'], 'e.morgan42@example.invalid')
                else:
                    self.assertEqual(mapped[1]['email'], '')

    def test_same_participant_reconnects_keep_one_presence_without_doubling_seconds(self):
        mapped = apply_reviewed_identities([record(name='Eva'), record('R2', 'G1', 'Morgan')],
                                          learners=self.learners)
        person = session_roster({'e.morgan42@example.invalid'}, mapped, complete=True)[0]
        self.assertEqual((person['status'], person['seconds']), ('present', 600))

    def test_organizers_and_known_accounts_are_not_reassigned_by_short_name(self):
        for role in ['organizer', 'coorganizer', 'co-organizer']:
            mapped = apply_reviewed_identities([{**record(name='Eva'), 'role': role}], learners=self.learners)[0]
            self.assertEqual(mapped['email'], '')
        mapped = apply_reviewed_identities([{**record(name='Eva'), 'email': 'other@example.invalid'}],
                                          learners=self.learners, protected_emails={'other@example.invalid'})[0]
        self.assertEqual(mapped['email'], 'other@example.invalid')

    def test_no_cross_roster_guess_or_invented_attendance(self):
        mapped = apply_reviewed_identities([record(name='Eva')], learners={
            'noah.patel@example.invalid': self.learners['noah.patel@example.invalid']})[0]
        self.assertEqual(mapped['email'], '')
        for seconds, complete, expected in [(180, True, 'absent'), (181, True, 'present'), (600, False, 'pending')]:
            mapped = apply_reviewed_identities([{**record(name='Eva'), 'total_attendance_seconds': seconds}],
                                              learners=self.learners)
            person = session_roster({'e.morgan42@example.invalid'}, mapped, complete=complete)[0]
            self.assertEqual(person['status'], expected)


class ReportedAccountMatchingTests(unittest.TestCase):
    learners = {'alex.morgan@example.invalid': {'name': 'Alexander Morgan', 'learnerProfileId': 7}}

    def test_one_account_with_conflicting_rejoin_names_cannot_credit_two_learners(self):
        learners = {**self.learners, 'noah.patel@example.invalid': {'name': 'Noah Patel', 'learnerProfileId': 8}}
        rows = [record(name='Morgan'), record('R2', 'G1', 'Patel')]
        mapped = apply_reviewed_identities(rows, learners=learners)
        self.assertTrue(all(row['identityReviewRequired'] for row in mapped))
        self.assertTrue(all(not row['email'] for row in mapped))
        self.assertEqual([row['email'] for row in rows], ['', ''])

    def test_direct_email_on_same_identity_blocks_conflicting_name_guess(self):
        learners = {**self.learners, 'noah.patel@example.invalid': {'name': 'Noah Patel', 'learnerProfileId': 8}}
        rows = [{**record(name='Morgan'), 'email': 'alex.morgan@example.invalid'}, record('R2', 'G1', 'Patel')]
        mapped = apply_reviewed_identities(rows, learners=learners)
        self.assertEqual(mapped[0]['email'], rows[0]['email'])
        self.assertFalse(mapped[0]['identityReviewRequired'])
        self.assertEqual(mapped[1]['email'], '')
        self.assertTrue(mapped[1]['identityReviewRequired'])

    def test_ambiguous_rejoin_prevents_same_accounts_unique_partial_guess(self):
        learners = {**self.learners, 'alex.patel@example.invalid': {'name': 'Alex Patel', 'learnerProfileId': 8}}
        rows = [record(name='Morgan'), record('R2', 'G1', 'Alex')]
        mapped = apply_reviewed_identities(rows, learners=learners)
        self.assertTrue(all(row['identityReviewRequired'] for row in mapped))
        self.assertTrue(all(not row['email'] for row in mapped))

    def test_email_ambiguity_is_retained_in_manual_review_rows(self):
        learners = {**self.learners, 'noah.morgan@example.invalid': {'name': 'Noah Morgan', 'learnerProfileId': 8}}
        rows = [{**record(name='Morgan'), 'email': 'unknown@another.invalid'}]
        mapped = apply_reviewed_identities(rows, learners=learners)
        person = unmatched_roster(mapped, complete=True)[0]
        self.assertTrue(person.get('identityAmbiguous'))
        self.assertIsNone(person.get('suggestedLearnerProfileId'))
        self.assertEqual(person['email'], rows[0]['email'])
        self.assertEqual(person['sourceRecordIds'], ['R1'])

    def test_same_email_without_object_id_cannot_split_between_learners(self):
        learners = {**self.learners, 'noah.patel@example.invalid': {'name': 'Noah Patel', 'learnerProfileId': 8}}
        rows = [{**record(name='Morgan', guest=''), 'email': 'shared@another.invalid'},
                {**record('R2', '', 'Patel'), 'email': 'shared@another.invalid'}]
        mapped = apply_reviewed_identities(rows, learners=learners)
        self.assertTrue(all(row['identityReviewRequired'] for row in mapped))
        self.assertTrue(all(row['email'] == 'shared@another.invalid' for row in mapped))

    def test_manual_decision_remains_and_blocks_conflicting_automatic_rejoin(self):
        learners = {**self.learners, 'noah.patel@example.invalid': {'name': 'Noah Patel', 'learnerProfileId': 8}}
        rows = [record(name='Morgan'), record('R2', 'G1', 'Patel')]
        manual = rule(identity_kind='record', identity_value='O:R1',
                      canonical_email='alex.morgan@example.invalid')
        mapped = apply_reviewed_identities(rows, learners=learners, rules=[manual])
        self.assertEqual(mapped[0]['email'], 'alex.morgan@example.invalid')
        self.assertFalse(mapped[0]['identityReviewRequired'])
        self.assertTrue(mapped[1]['identityReviewRequired'])

    def test_revoked_match_cannot_be_bypassed_by_same_account_rejoining_with_new_name(self):
        rows = [record(name='Morgan'), record('R2', 'G1', 'Alexander')]
        mapped = apply_reviewed_identities(rows, learners=self.learners,
            rules=[rule(identity_value='morgan', active=False)])
        self.assertTrue(all(row['identityReviewRequired'] for row in mapped))
        self.assertTrue(all(not row['email'] for row in mapped))

    def test_rejoins_from_separate_tenants_do_not_share_account_identity(self):
        learners = {**self.learners, 'noah.patel@example.invalid': {'name': 'Noah Patel', 'learnerProfileId': 8}}
        rows = [record(name='Morgan'), record('R2', 'G1', 'Patel')]
        for row, tenant in zip(rows, ('COLLEGE-A', 'COLLEGE-B')):
            row['raw_data']['identity']['tenantId'] = tenant
        mapped = apply_reviewed_identities(rows, learners=learners)
        self.assertEqual([row['email'] for row in mapped], ['alex.morgan@example.invalid', 'noah.patel@example.invalid'])
        self.assertFalse(any(row['identityReviewRequired'] for row in mapped))

    def test_unique_match_is_accepted_with_same_different_or_missing_tenant(self):
        # Tenant agreement may support identity review; disagreement or missing
        # tenant evidence must never veto an otherwise unique learner match.
        for tenant in ('COLLEGE', 'EXTERNAL-ORGANISATION', None):
            for name, email in [('Morgan', 'different@personal.invalid'),
                                ('Unknown Participant', 'alex@personal.invalid')]:
                with self.subTest(tenant=tenant, name=name, email=email):
                    raw = {**record(name=name), 'email': email, 'role': 'Presenter'}
                    raw['raw_data']['identity']['tenantId'] = tenant
                    mapped = apply_reviewed_identities([raw], learners=self.learners)[0]
                    self.assertEqual(mapped['email'], 'alex.morgan@example.invalid')
                    self.assertTrue(mapped['identityRule']['automatic'])
                    self.assertFalse(mapped['identityReviewRequired'])
                    attendance = session_roster(set(self.learners), [mapped], complete=True)[0]
                    self.assertEqual((attendance['status'], attendance['seconds']), ('present', 600))
                    self.assertEqual(raw['email'], email)

    def test_presenter_with_different_email_matches_unique_name_or_local_part(self):
        for name, email in [('Alex Morgan', 'alex.morgan@another.invalid'),
                            ('Unknown', 'alex@another.invalid'), ('Unknown', 'morgan@another.invalid'),
                            ('Alexander', 'different@another.invalid'), ('Morgan', ''),
                            ('Morgan Unknown', '')]:
            with self.subTest(name=name, email=email):
                raw = {**record(name=name), 'email': email, 'role': 'Presenter'}
                mapped = apply_reviewed_identities([raw], learners=self.learners)[0]
                self.assertEqual(mapped['email'], 'alex.morgan@example.invalid')
                self.assertTrue(mapped['identityRule']['automatic'])
                self.assertEqual(raw['email'], email)

    def test_any_other_similar_learner_requires_review_even_with_one_exact_candidate(self):
        raw = {**record(name='Alex Morgan'), 'email': 'alex.morgan@another.invalid', 'role': 'presenter'}
        for email, name in [('other@example.invalid', 'Alice Morgan'),
                            ('second@example.invalid', 'Noah Morgen'),
                            ('alex.patel@example.invalid', 'Noah Patel')]:
            with self.subTest(email=email):
                learners = {**self.learners, email: {'name': name, 'learnerProfileId': 8}}
                mapped = apply_reviewed_identities([raw], learners=learners)[0]
                self.assertEqual(mapped['email'], raw['email'])
                self.assertTrue(mapped['identityAmbiguous'])
                self.assertTrue(mapped['identityReviewRequired'])

    def test_name_and_local_part_pointing_to_different_people_require_review(self):
        learners = {**self.learners, 'noah.patel@example.invalid': {'name': 'Noah Patel', 'learnerProfileId': 8}}
        mapped = apply_reviewed_identities([{**record(name='Morgan'), 'email': 'noah@another.invalid'}], learners=learners)[0]
        self.assertTrue(mapped['identityReviewRequired'])

    def test_direct_email_manual_link_and_revocation_remain_authoritative(self):
        raw = {**record(name='Unrelated'), 'email': 'alex.morgan@example.invalid', 'role': 'presenter'}
        self.assertEqual(apply_reviewed_identities([raw], learners=self.learners)[0]['email'], raw['email'])
        raw['email'] = 'alex@another.invalid'
        learners = {**self.learners, 'reviewed@example.invalid': {'name': 'Reviewed Learner', 'learnerProfileId': 8}}
        for active in (True, False):
            mapped = apply_reviewed_identities([raw], learners=learners, rules=[rule(
                identity_kind='email', identity_value=raw['email'], active=active,
                canonical_email='reviewed@example.invalid', learner_profile_id=8)])[0]
            self.assertEqual(mapped['email'], 'reviewed@example.invalid' if active else raw['email'])

    def test_staff_or_other_roster_identity_is_never_guessed(self):
        raw = {**record(name='Morgan'), 'email': 'staff@another.invalid', 'role': 'presenter'}
        mapped = apply_reviewed_identities([raw], learners=self.learners, protected_emails={raw['email']})[0]
        self.assertEqual(mapped['email'], raw['email'])
        self.assertIsNone(mapped['identityRule'])

    def test_shared_tenant_alone_never_identifies_or_disambiguates_a_learner(self):
        raw = {**record(name='Unrelated'), 'email': 'unknown@example.invalid',
               'raw_data': {'identity': {'id': 'G1', 'displayName': 'Unrelated', 'tenantId': 'same-college'}}}
        mapped = apply_reviewed_identities([raw], learners=self.learners)[0]
        self.assertEqual(mapped['email'], raw['email'])
        self.assertIsNone(mapped['identityRule'])

    def test_two_distinct_accounts_cannot_claim_one_learner_and_raw_email_is_retained(self):
        raw = [{**record(name='Morgan'), 'email': 'alex@another.invalid'},
               {**record('R2', 'G2', 'Morgan'), 'email': 'morgan@another.invalid'}]
        mapped = apply_reviewed_identities(raw, learners=self.learners)
        self.assertTrue(all(row['identityReviewRequired'] for row in mapped))
        self.assertEqual([row['email'] for row in mapped], [row['email'] for row in raw])


class CorrectionEndpointTests(unittest.TestCase):
    req = base.EndpointTests.req

    def setUp(self):
        base.EndpointTests.setUp(self)
        self.rules = []
        self.raw = [record()]
        self.roster = [{'learner_profile_id': 7, 'learner_email': 'a@example.invalid', 'learner_name': 'Learner A'},
                       {'learner_profile_id': 8, 'learner_email': 'b@example.invalid', 'learner_name': 'Learner B'}]
        def read(sql, params=()):
            if 'JOIN curriculum.live_sessions' in sql:
                return [{'id': 'O', 'module_catalogue_id': 'M'}]
            if 'live_session_learner_attendance' in sql:
                return self.roster
            if 'SELECT * FROM curriculum.live_session_attendance' in sql:
                return self.raw
            return []
        self.ns['read'].side_effect = read
        self.ns['identity_rules'].side_effect = lambda *_args: self.rules
        self.cursor.fetchone.return_value = ('M',)
        self.reporting = types.ModuleType('learner_api.teams_attendance')
        self.reporting.sync_verified_teams_attendance_reporting = Mock(return_value=2)
        modules = patch.dict(sys.modules, {'learner_api.teams_attendance': self.reporting})
        modules.start(); self.addCleanup(modules.stop)

    def submit(self, role='staff', **data):
        request = self.req(role, method='POST')
        request.login_account = request.account
        request.body = json.dumps({'sourceRecordIds': ['R1'], 'learnerProfileId': 7, **data}).encode()
        return self.ns['link_attendance_alias'](request, 'S', 1)

    def writes(self, table='rules'):
        return [call.args for call in self.cursor.execute.call_args_list
                if f'INSERT INTO curriculum.live_session_attendance_identity_{table}' in call.args[0]]

    def test_link_saves_module_rule_and_history_and_recalculates(self):
        response = self.submit()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['scope'], 'module')
        self.assertEqual(self.writes()[0][1][:5], ['M', 'guest_name', 'example guest', 7, 'a@example.invalid'])
        self.assertEqual(len(self.writes('audit')), 1)
        self.reporting.sync_verified_teams_attendance_reporting.assert_called_once_with(module_refs=['M'])

    def test_correct_link_uses_previous_revision_and_retains_before_snapshot(self):
        self.rules = [rule()]
        response = self.submit(action='change', learnerProfileId=8, expectedRevision=1, expectedLearnerProfileId=7,
                               identityKind='guest_name', identityValue='example guest')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.writes()[0][1][3], 8)
        audit = self.writes('audit')[0][1]
        self.assertEqual(json.loads(audit[-2])['learner_profile_id'], 7)
        self.assertEqual(json.loads(audit[-1])['learner_profile_id'], 8)

    def test_stale_correction_cannot_overwrite_another_staff_decision(self):
        self.rules = [rule(revision=2)]
        response = self.submit(action='change', learnerProfileId=8, expectedRevision=1, expectedLearnerProfileId=7)
        self.assertEqual(response.status_code, 409)
        self.assertFalse(self.writes())
        self.reporting.sync_verified_teams_attendance_reporting.assert_not_called()

    def test_unlink_keeps_revoked_rule_and_audit(self):
        self.rules = [rule()]
        response = self.submit(action='unlink', learnerProfileId=0, expectedRevision=1, expectedLearnerProfileId=7)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.writes()[0][1][-2])
        self.assertEqual(len(self.writes('audit')), 1)

    def test_retry_existing_link_is_idempotent_but_retries_reporting(self):
        self.rules = [rule()]
        self.assertEqual(self.submit().status_code, 200)
        self.assertFalse(self.writes())
        self.reporting.sync_verified_teams_attendance_reporting.assert_called_once()

    def test_learner_employer_and_unauthenticated_cannot_write(self):
        for role in ['learner', 'employer', None]:
            for action in ['link', 'change', 'unlink']:
                with self.subTest(role=role, action=action):
                    self.assertIn(self.submit(role, action=action).status_code, [401, 403])
        self.cursor.execute.assert_not_called()

    def test_admin_can_link_change_unlink_and_relink_with_audited_history(self):
        original = json.dumps(self.raw, sort_keys=True)
        steps = [('link', 7, 0, 0), ('change', 8, 1, 7),
                 ('unlink', 0, 2, 8), ('link', 7, 0, 0)]
        previous = {}
        for revision, (action, learner, expected_revision, expected_learner) in enumerate(steps, 1):
            with self.subTest(action=action, revision=revision):
                response = self.submit('admin', action=action, learnerProfileId=learner,
                    expectedRevision=expected_revision, expectedLearnerProfileId=expected_learner)
                self.assertEqual(response.status_code, 200)
                audit = self.writes('audit')[-1][1]
                self.assertEqual(json.loads(audit[-2]), previous)
                previous = json.loads(audit[-1])
                self.assertEqual(previous['revision'], revision)
                self.assertEqual(previous['active'], action != 'unlink')
                self.rules = [previous]
                mapped = apply_reviewed_identities([record(occurrence='NEXT')], rules=self.rules)
                expected_email = '' if action == 'unlink' else ('a@example.invalid' if learner == 7 else 'b@example.invalid')
                self.assertEqual(mapped[0]['email'], expected_email)
        self.assertEqual(len(self.writes('audit')), 4)
        self.assertEqual(self.reporting.sync_verified_teams_attendance_reporting.call_count, 4)
        self.assertEqual(json.dumps(self.raw, sort_keys=True), original)
        self.assertTrue(all(call.args[0].lstrip().startswith(('SELECT ', 'INSERT INTO curriculum.live_session_attendance_identity_'))
                            for call in self.cursor.execute.call_args_list))

    def test_audit_actor_comes_from_authenticated_admin_not_client_or_other_attribute(self):
        request = self.req('admin', method='POST')
        request.login_account = types.SimpleNamespace(role='admin', email='admin@example.invalid', subject_id=42)
        self.ns['authenticate_request'] = lambda req: req.login_account
        request.account.email = 'wrong@example.invalid'
        request.body = json.dumps({'sourceRecordIds': ['R1'], 'learnerProfileId': 7,
                                   'actor': 'spoofed@example.invalid'}).encode()
        response = self.ns['link_attendance_alias'](request, 'S', 1)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.writes('audit')[0][1][4], 'admin@example.invalid')

    def test_foreign_module_and_foreign_learner_are_rejected(self):
        self.assertEqual(self.submit(moduleId='OTHER').status_code, 400)
        self.assertEqual(self.submit(learnerProfileId=999).status_code, 400)
        self.assertFalse(self.writes())

    def test_unassigned_presenter_can_be_reviewed_but_organizer_cannot(self):
        self.raw[0]['role'] = 'Presenter'
        self.assertEqual(self.submit().status_code, 200)
        self.cursor.reset_mock()
        self.raw[0]['role'] = 'Organizer'
        self.assertEqual(self.submit().status_code, 400)
        self.assertFalse(self.writes())

    def test_explicit_staff_presenter_is_rejected_by_server_even_with_attendee_role(self):
        self.raw[0].update(email='staff@example.invalid', role='attendee')
        previous_read = self.ns['read'].side_effect
        def read(sql, params=()):
            rows = previous_read(sql, params)
            if 'JOIN curriculum.live_sessions' in sql:
                rows[0]['presenters'] = ['staff@example.invalid']
            return rows
        self.ns['read'].side_effect = read
        self.assertEqual(self.submit(aliasEmail='staff@example.invalid').status_code, 400)
        self.assertFalse(self.writes())

    def test_fabricated_source_id_is_rejected(self):
        self.assertEqual(self.submit(sourceRecordIds=['MISSING']).status_code, 404)
        self.assertFalse(self.writes())

    def test_collision_review_is_session_scoped(self):
        self.raw.append(record('R2', 'G2'))
        self.assertEqual(self.submit()['scope'], 'session')
        self.assertEqual(self.writes()[0][1][:3], ['M', 'record', 'O:R1'])

    def test_reporting_failure_is_explicit_after_link_is_saved(self):
        self.reporting.sync_verified_teams_attendance_reporting.side_effect = RuntimeError('synthetic failure')
        with self.assertLogs('test', level='ERROR'):
            response = self.submit()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['recalculation'], 'failed')
        self.assertEqual(len(self.writes()), 1)

    def test_automatic_match_can_be_corrected_with_server_verified_previous_learner(self):
        self.roster[0]['learner_name'] = 'Example Guest'
        response = self.submit(action='change', learnerProfileId=8, expectedRevision=0,
            expectedLearnerProfileId=7, identityKind='guest_name', identityValue='example guest')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.writes()[0][1][3], 8)
        self.assertTrue(json.loads(self.writes('audit')[0][1][-2])['automatic'])

    def test_automatic_match_can_be_unlinked_and_blocks_future_auto_matching(self):
        self.roster[0]['learner_name'] = 'Example Guest'
        response = self.submit(action='unlink', learnerProfileId=0, expectedRevision=0,
            expectedLearnerProfileId=7, identityKind='guest_name', identityValue='example guest')
        self.assertEqual(response.status_code, 200)
        after = json.loads(self.writes('audit')[0][1][-1])
        self.assertFalse(after['active'])
        mapped = apply_reviewed_identities([record(occurrence='NEXT')], rules=[after], learners=AutomaticNameTests.learners)
        self.assertEqual(mapped[0]['email'], '')

    def test_stale_automatic_correction_is_rejected_after_name_becomes_ambiguous(self):
        for learner in self.roster:
            learner['learner_name'] = 'Example Guest'
        response = self.submit(action='change', learnerProfileId=8, expectedRevision=0,
            expectedLearnerProfileId=7, identityKind='guest_name', identityValue='example guest')
        self.assertEqual(response.status_code, 409)
        self.assertFalse(self.writes())

    def test_unique_first_visit_replaces_stale_absence_and_exposes_correctable_auto_match(self):
        self.roster[0]['learner_name'] = 'Example Guest'
        self.ns['apply_recovery'] = lambda rows: None
        saved = [{**learner, 'occurrence_id': 'O', 'attendance_status': 'absent', 'attended_seconds': 0}
                 for learner in self.roster]
        self.ns['read'].side_effect = [[{'id': 'O', 'session_number': 1, 'status': 'completed',
            'attendance_report_id': 'REPORT', 'actual_end': '2026-10-01T10:00Z',
            'scheduled_start': '2026-10-01T09:00Z', 'scheduled_end': '2026-10-01T10:00Z'}],
            self.raw, saved, [], []]
        result = self.ns['result_rows']({'id': 'S', 'module_catalogue_id': 'M'})[0]
        people = {row['email']: row for row in result['attendance']}
        self.assertEqual((people['a@example.invalid']['status'], people['a@example.invalid']['seconds']), ('present', 600))
        self.assertEqual(people['b@example.invalid']['status'], 'absent')
        self.assertEqual(result['unmatchedAttendance'], [])
        self.assertTrue(result['linkedIdentities'][0]['automatic'])
        self.cursor.execute.assert_not_called()

    def test_empty_reporting_refresh_is_not_reported_as_complete(self):
        self.reporting.sync_verified_teams_attendance_reporting.return_value = 0
        self.assertEqual(self.submit()['recalculation'], 'pending')
        self.assertEqual(len(self.writes()), 1)

    def test_short_name_and_local_part_replace_stale_absence_without_writing_evidence(self):
        self.roster[0].update(learner_name='Eva Morgan', learner_email='e.morgan42@example.invalid')
        self.ns['apply_recovery'] = lambda rows: None
        for name in ['eva (Unverified)', 'morgan', 'emorgan', 'Eva Morgna']:
            with self.subTest(name=name):
                raw = [record(name=name)]
                saved = [{**learner, 'occurrence_id': 'O', 'attendance_status': 'absent', 'attended_seconds': 0}
                         for learner in self.roster]
                self.ns['read'].side_effect = [[{'id': 'O', 'session_number': 1, 'status': 'completed',
                    'attendance_report_id': 'REPORT', 'actual_end': '2026-10-01T10:00Z',
                    'scheduled_start': '2026-10-01T09:00Z', 'scheduled_end': '2026-10-01T10:00Z'}],
                    raw, saved, [], []]
                result = self.ns['result_rows']({'id': 'S', 'module_catalogue_id': 'M'})[0]
                people = {row['email']: row for row in result['attendance']}
                self.assertEqual(people['e.morgan42@example.invalid']['status'], 'present')
                self.assertEqual(people['b@example.invalid']['status'], 'absent')
                self.assertEqual(result['unmatchedAttendance'], [])
                self.assertTrue(result['linkedIdentities'][0]['automatic'])
                self.assertEqual(raw[0]['email'], '')
                self.cursor.execute.assert_not_called()

    def test_collision_can_link_different_learner_and_disables_recurring_guess(self):
        self.rules = [rule()]
        self.raw.append(record('R2', 'G2'))
        response = self.submit(sourceRecordIds=['R2'], learnerProfileId=8)
        self.assertEqual(response.status_code, 200)
        writes = self.writes()
        self.assertEqual(writes[0][1][:5], ['M', 'record', 'O:R2', 8, 'b@example.invalid'])
        self.assertEqual(writes[1][1][:3], ['M', 'guest_name', 'example guest'])
        self.assertFalse(writes[1][1][-2])
        self.assertEqual(len(self.writes('audit')), 2)

    def test_shared_module_register_uses_reviewed_evidence_instead_of_stale_absence(self):
        self.rules = [rule(canonical_email='b@example.invalid', learner_profile_id=8)]
        self.ns['apply_recovery'] = lambda rows: None
        self.ns['replaced_module_register_rows'].return_value = [
            {**learner, 'source_occurrence_id': 'O', 'occurrence_id': None,
             'attendance_status': 'present' if learner['learner_profile_id'] == 7 else 'absent',
             'attended_seconds': 600 if learner['learner_profile_id'] == 7 else 0}
            for learner in self.roster]
        self.ns['read'].side_effect = [
            [{'id': 'O', 'session_number': 1, 'status': 'completed', 'attendance_report_id': 'REPORT',
              'actual_end': '2026-10-01T10:00Z', 'scheduled_start': '2026-10-01T09:00Z',
              'scheduled_end': '2026-10-01T10:00Z'}], self.raw, [], [], [],
        ]
        results = self.ns['result_rows']({'id': 'S', 'module_catalogue_id': 'SOURCE'}, module_catalogue_id='M')
        people = {row['email']: row for row in results[0]['attendance']}
        self.assertEqual((people['a@example.invalid']['status'], people['a@example.invalid']['seconds']), ('absent', 0))
        self.assertEqual((people['b@example.invalid']['status'], people['b@example.invalid']['seconds']), ('present', 600))
        self.assertEqual(results[0]['unmatchedAttendance'], [])
        self.assertEqual(results[0]['linkedIdentities'][0]['learnerProfileId'], 8)


class MigrationHistoryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        connection = self.db
        class Cursor:
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                pass
            def execute(self, sql, params=()):
                return connection.execute(sql.replace('curriculum.', '').replace('%s', '?'), params)
        self.cursor = Cursor()
        namespace = {'json': json}
        base.functions(base.ROOT / 'migrations/0071_attendance_identity_rules.py', {'provision'}, namespace)
        namespace['provision'](None, types.SimpleNamespace(connection=types.SimpleNamespace(vendor='sqlite', cursor=Cursor)))
        self.db.commit()
        base.functions(base.ROOT / 'attendance' / 'infrastructure' / 'attendance_link_store.py', {'save_rule'}, namespace)
        self.save = namespace['save_rule']

    def test_migration_and_corrections_keep_immutable_before_after_history(self):
        with self.db:
            before = self.save(self.cursor, 'M', ('guest_name', 'example guest'), None, rule(), 'synthetic-staff')
        with self.db:
            self.save(self.cursor, 'M', ('guest_name', 'example guest'), before,
                      rule(learner_profile_id=8, canonical_email='b@example.invalid'), 'synthetic-staff')
        self.assertEqual(self.db.execute('SELECT learner_profile_id,revision FROM live_session_attendance_identity_rules').fetchone(), (8, 2))
        audits = self.db.execute('SELECT before_snapshot,after_snapshot FROM live_session_attendance_identity_audit ORDER BY revision').fetchall()
        self.assertEqual(len(audits), 2)
        self.assertEqual(json.loads(audits[0][1])['learner_profile_id'], 7)
        self.assertEqual(json.loads(audits[1][0])['learner_profile_id'], 7)
        self.assertEqual(json.loads(audits[1][1])['learner_profile_id'], 8)

    def test_rule_and_audit_roll_back_together(self):
        with self.assertRaises(RuntimeError):
            with self.db:
                self.save(self.cursor, 'M', ('guest_name', 'example guest'), None, rule(), 'synthetic-staff')
                raise RuntimeError('synthetic failure before commit')
        self.assertEqual(self.db.execute('SELECT count(*) FROM live_session_attendance_identity_rules').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM live_session_attendance_identity_audit').fetchone()[0], 0)


class SharedModuleRosterTests(unittest.TestCase):
    def test_shared_module_without_own_occurrences_keeps_its_own_learners(self):
        occurrences = [{'id': 'SOURCE-O', 'attendance_report_id': 'REPORT',
                        'actual_end': '2026-10-01T10:00Z'}]
        # Resolve the shared occurrence, then read only the destination's saved
        # attendance. Current members come from the normalized roster boundary.
        read = Mock(side_effect=[[], occurrences, []])
        membership = types.ModuleType('curriculum_api.attendance.infrastructure.membership_reads')
        membership.module_roster = Mock(return_value=[{
            'learner_profile_id': 33, 'learner_email': 'destination@example.invalid',
        }])
        namespace = {'read': read, '__package__': 'curriculum_api'}
        base.functions(base.ROOT / 'session_results.py', {
            'replaced_module_register_rows', 'effective_module_register_rows',
        }, namespace)
        replaced = types.ModuleType('learner_api.replaced_teams_attendance')
        replaced.REPLACED_ATTENDANCE_LATERAL_SQL = 'LEFT JOIN LATERAL (SELECT NULL) replaced_attendance ON true'
        with patch.dict(sys.modules, {
            'learner_api.replaced_teams_attendance': replaced,
            'curriculum_api.attendance.infrastructure.membership_reads': membership,
        }):
            rows = namespace['replaced_module_register_rows']('DEST', ['SOURCE-O'])
        self.assertEqual(rows[0], {'source_occurrence_id': 'SOURCE-O', 'learner_profile_id': None})
        self.assertEqual([row['learner_profile_id'] for row in rows[1:]], [33])
        self.assertEqual(rows[1]['learner_email'], 'destination@example.invalid')
        self.assertEqual(rows[1]['source_occurrence_id'], 'SOURCE-O')
        self.assertEqual((rows[1]['attendance_status'], rows[1]['attended_seconds']), ('absent', 0))
        membership.module_roster.assert_called_once_with('DEST')
        self.assertEqual(read.call_count, 3)
        query, params = read.call_args_list[1].args
        self.assertIn('teams_shared_source_module_id', query)
        self.assertIn('WITH RECURSIVE shared', query)
        self.assertNotIn('learner_training_plan_modules', query)
        self.assertEqual(params, ['DEST', ['SOURCE-O']])
        saved_query, saved_params = read.call_args_list[2].args
        self.assertIn('FROM curriculum.live_session_learner_attendance', saved_query)
        self.assertIn('module_catalogue_id=%s AND occurrence_id=ANY(%s)', saved_query)
        self.assertEqual(saved_params, ['DEST', ['SOURCE-O']])


class AttendanceBotReviewTests(unittest.TestCase):
    def test_explicit_assistants_are_hidden_but_unknown_humans_are_not(self):
        for name in ('Example Notetaker', "Example's Fathom Notetaker", 'Fireflies.ai Notetaker Example', 'Example Note-taker'):
            with self.subTest(name=name):
                self.assertTrue(attendance_bot({'display_name': name}))
        for name in ('Unknown Guest', 'Aniko', 'Robert Botley', 'Fathom', 'Guest 123'):
            with self.subTest(name=name):
                self.assertFalse(attendance_bot({'display_name': name}))
        self.assertTrue(attendance_bot({'email': 'recorder@fireflies.ai'}))
        self.assertFalse(attendance_bot({'email': 'fireflies.ai@example.invalid'}))


if __name__ == '__main__':
    unittest.main(verbosity=2)
