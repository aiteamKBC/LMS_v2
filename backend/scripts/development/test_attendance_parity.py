"""Pure parity and historical attribution guards; no database startup."""
import unittest

from compare_shared_lecture_attendance import compare
from sync_shared_attendance_corrections import actor_matches, utc_timestamp


def learner(attended=1, outcomes=(('a', 'present'), ('b', 'absent'))):
    return {'status': 'verified', 'summary': {'programme': {'attended': attended, 'total': 2}},
            'facts': [{'identity': key, 'outcome': [status, True]} for key, status in outcomes]}


class AttendanceParityTests(unittest.TestCase):
    def test_matching_totals_do_not_hide_swapped_attendance(self):
        counts, differences = compare({'one': learner()},
            {'one': learner(outcomes=(('a', 'absent'), ('b', 'present')))})
        self.assertEqual(counts['programme_matches'], 1)
        self.assertEqual(counts['programme_and_register_match'], 0)
        self.assertEqual(len(differences['one']['changed']), 2)

    def test_failed_read_is_not_zero_or_matching_attendance(self):
        counts, differences = compare({'one': {'status': 'blocked'}}, {'one': learner()})
        self.assertEqual(counts['unverified'], 1)
        self.assertEqual(counts['programme_matches'], 0)
        self.assertEqual(differences['one']['status'], 'blocked')

    def test_equal_total_does_not_hide_a_different_session(self):
        counts, differences = compare({'one': learner()},
            {'one': learner(outcomes=(('a', 'present'), ('c', 'absent')))})
        self.assertEqual(counts['programme_and_register_match'], 0)
        self.assertEqual(len(differences['one']['source_only']), 1)
        self.assertEqual(len(differences['one']['dev_only']), 1)

    def test_other_learner_is_never_compared_as_a_match(self):
        counts, differences = compare({'one': learner()}, {'two': learner()})
        self.assertEqual(dict(counts), {})
        self.assertEqual(differences, {})

    def test_full_match_requires_same_total_and_session_outcomes(self):
        counts, differences = compare({'one': learner()}, {'one': learner()})
        self.assertEqual(counts['programme_and_register_match'], 1)
        self.assertFalse(differences)


class HistoricalActorTests(unittest.TestCase):
    def test_timestamp_conversion_preserves_utc_instant(self):
        self.assertEqual(utc_timestamp('2026-06-01T11:00:00+01:00'), '2026-06-01T10:00:00')

    def test_postgres_fraction_format_does_not_change_timestamp(self):
        self.assertTrue(actor_matches({'created_at': '2026-06-01T10:00:00.1234'},
                                      {'created_at': '2026-06-01T10:00:00.123400'}))

    def test_historical_actor_must_not_gain_access_or_visibility(self):
        intended = {'coach_access_enabled': False, 'directory_visible': False}
        self.assertFalse(actor_matches({**intended, 'coach_access_enabled': True}, intended))
        self.assertFalse(actor_matches({**intended, 'directory_visible': True}, intended))

    def test_actor_identity_and_time_drift_are_rejected(self):
        self.assertFalse(actor_matches({'email': 'other@example.invalid'}, {'email': 'original@example.invalid'}))
        self.assertFalse(actor_matches({'updated_at': '2026-06-02T10:00:00'},
                                       {'updated_at': '2026-06-01T10:00:00'}))


if __name__ == '__main__':
    unittest.main()
