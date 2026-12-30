"""Anonymous Teams rejoins must not read as two people with one name.

Teams issues a fresh identity id on every anonymous connection, so a learner
who drops and comes back was reported as several participants, flagged as a
same-name collision and published as an absence despite full attendance.

Stdlib/AST only: no Django setup, database or network.
Run: python -B -m curriculum_api.test_attendance_anonymous_rejoin_no_db
"""
import ast
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).parent
if 'curriculum_api' not in sys.modules:
    package = types.ModuleType('curriculum_api')
    package.__path__ = [str(ROOT)]
    sys.modules['curriculum_api'] = package

from curriculum_api.attendance_link_policy import (ambiguous_guest_names,
    anonymous_rejoin_identities, apply_reviewed_identities)

LEARNER = 'aniko.kovacs@example.com'
ROSTER = {LEARNER: {'name': 'Aniko Kovacs', 'learnerProfileId': 711}}


def visit(start, end):
    return {'joinDateTime': f'2026-12-02T{start}:00Z', 'leaveDateTime': f'2026-12-02T{end}:00Z'}


def record(record_id, name, identity_id, visits, *, tenant='', email='', role='Attendee'):
    """A stored evidence row: display_name is empty, as the sync saved it."""
    identity = {'id': identity_id, 'displayName': name,
                '@odata.type': '#microsoft.graph.communicationsUserIdentity'}
    if tenant:
        identity['tenantId'] = tenant
    return {'id': record_id, 'occurrence_id': 'OCC-1', 'email': email, 'display_name': '',
            'role': role, 'intervals': list(visits), 'raw_data': {'identity': identity}}


class AnonymousRejoinTests(unittest.TestCase):
    def test_non_overlapping_rejoin_is_one_person(self):
        records = [record('ATT-1', 'Aniko', 'join-1', [visit('12:00', '12:01')]),
                   record('ATT-2', 'Aniko', 'join-2', [visit('12:02', '14:00')])]
        collapsed = anonymous_rejoin_identities(records)
        self.assertEqual(set(collapsed), {'ATT-1', 'ATT-2'})
        self.assertEqual(len(set(collapsed.values())), 1, 'both rows share one identity')
        self.assertEqual(ambiguous_guest_names(records), set())

    def test_overlapping_visits_stay_two_people(self):
        """Two namesakes in the room at once must still be reviewed by hand."""
        records = [record('ATT-1', 'Aniko', 'join-1', [visit('12:00', '13:00')]),
                   record('ATT-2', 'Aniko', 'join-2', [visit('12:30', '14:00')])]
        self.assertEqual(anonymous_rejoin_identities(records), {})
        self.assertEqual(ambiguous_guest_names(records), {'aniko'})

    def test_rows_without_times_stay_separate(self):
        records = [record('ATT-1', 'Aniko', 'join-1', []),
                   record('ATT-2', 'Aniko', 'join-2', [visit('12:02', '14:00')])]
        self.assertEqual(anonymous_rejoin_identities(records), {})
        self.assertEqual(ambiguous_guest_names(records), {'aniko'})

    def test_signed_in_accounts_are_never_collapsed(self):
        """A tenant account id is stable, so two of them are two people."""
        records = [record('ATT-1', 'Aniko', 'user-1', [visit('12:00', '12:30')], tenant='T1'),
                   record('ATT-2', 'Aniko', 'user-2', [visit('12:31', '14:00')], tenant='T1')]
        self.assertEqual(anonymous_rejoin_identities(records), {})
        self.assertEqual(ambiguous_guest_names(records), {'aniko'})

    def test_rejoined_learner_is_matched_to_the_roster(self):
        records = [record('ATT-1', 'Aniko', 'join-1', [visit('12:00', '12:01')]),
                   record('ATT-2', 'Aniko', 'join-2', [visit('12:02', '14:00')])]
        resolved = apply_reviewed_identities(records, learners=ROSTER)
        self.assertEqual([row['email'] for row in resolved], [LEARNER, LEARNER])
        self.assertEqual([row['identityReviewRequired'] for row in resolved], [False, False])

    def test_overlapping_namesakes_are_not_credited(self):
        records = [record('ATT-1', 'Aniko', 'join-1', [visit('12:00', '13:00')]),
                   record('ATT-2', 'Aniko', 'join-2', [visit('12:30', '14:00')])]
        resolved = apply_reviewed_identities(records, learners=ROSTER)
        self.assertTrue(all(row['identityReviewRequired'] for row in resolved))
        self.assertTrue(all(row['identityAmbiguous'] for row in resolved))


class IngestionIdentityTests(unittest.TestCase):
    """The sync must store the display name Graph reports for an anonymous joiner."""

    @classmethod
    def setUpClass(cls):
        # On this branch the readers live in the meetings domain module, which
        # curriculum_api.views and coach_api re-export.
        import json
        import re
        owner = ROOT / 'meetings' / 'domain' / 'attendance_policy.py'
        cls.ns = {'__package__': 'curriculum_api.meetings.domain',
                  '__name__': 'curriculum_api.meetings.domain.attendance_policy',
                  'json': json, 're': re, 'clean_str': lambda value: str(value or '').strip()}
        names = {'attendance_identity', 'attendance_display_name'}
        tree = ast.parse(owner.read_text(encoding='utf-8-sig'))
        nodes = [node for node in tree.body
                 if isinstance(node, ast.FunctionDef) and node.name in names]
        assert len(nodes) == len(names), names
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(owner), 'exec'), cls.ns)

    def test_flat_identity_shape_is_read(self):
        """Graph's current shape: identity {id, displayName} with no nesting."""
        item = {'identity': {'id': 'join-1', 'displayName': 'Aniko',
                             '@odata.type': '#microsoft.graph.communicationsUserIdentity'}}
        self.assertEqual(self.ns['attendance_identity'](item), ('Aniko', 'join-1'))
        self.assertEqual(self.ns['attendance_display_name'](item), 'Aniko')

    def test_legacy_nested_identity_still_read(self):
        item = {'identity': {'user': {'id': 'u1', 'displayName': 'Legacy User'}}}
        self.assertEqual(self.ns['attendance_identity'](item), ('Legacy User', 'u1'))

    def test_email_local_part_fallback_kept(self):
        self.assertEqual(self.ns['attendance_display_name']({'emailAddress': 'jo.bloggs@example.com'}),
                         'Jo Bloggs')


if __name__ == '__main__':
    unittest.main()
