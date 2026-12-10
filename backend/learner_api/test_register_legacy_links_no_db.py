"""Linked KBC register mirrors of Teams occurrences; synthetic rows, no database I/O."""
from datetime import date, datetime, time, timezone

from django.test import SimpleTestCase

from .attendance_lectures import _merge_register_duplicates
from .attendance_rules import attendance_outcome
from .live_session_progress import project_live_credits

MODULE = 'MOD-20260822F0AC1422DF9E'
NATIVE_TITLE = 'Ray-Project Management Professional-June 2026'
LEGACY_TITLE = 'Ray | PMP – June 2026'
NOW = datetime(2026, 12, 9, 18, tzinfo=timezone.utc)


def teams(day, status, occurrence='OCC-1', module=MODULE, title=NATIVE_TITLE, **extra):
    start = datetime(day.year, day.month, day.day, 9, tzinfo=timezone.utc)
    return {'learner_id': 1, 'source': 'microsoft-teams', 'session_id': occurrence,
            'occurrence_id': occurrence, 'module_catalogue_id': module, 'module_title': title,
            'session_date': day, 'session_start_time': time(9), 'attendance_status': status,
            'scheduled_start': start, 'scheduled_end': start.replace(hour=11), **extra}


def legacy(day, status, title=LEGACY_TITLE):
    return {'learner_id': 1, 'source': 'kbc-attendance', 'session_id': f'14180_{day}_{title}',
            'module_title': title, 'session_date': day, 'session_start_time': None,
            'attendance_status': status}


class LinkedLegacyRegisterTests(SimpleTestCase):
    day = date(2026, 7, 22)

    def merged(self, *rows):
        return _merge_register_duplicates(list(rows))

    def test_linked_mirror_counts_once_and_register_present_wins(self):
        for teams_status in ('absent', 'unmarked', 'pending'):
            with self.subTest(teams_status=teams_status):
                rows = self.merged(teams(self.day, teams_status), legacy(self.day, 'present'))
                self.assertEqual(len(rows), 1)
                row = rows[0]
                self.assertEqual(row['source'], 'microsoft-teams')
                self.assertEqual(row['attendance_status'], 'present')
                self.assertEqual(row['raw_attendance_status'], teams_status)
                self.assertEqual(attendance_outcome(row, NOW), ('present', True))

    def test_teams_present_is_never_replaced(self):
        rows = self.merged(teams(self.day, 'present'), legacy(self.day, 'absent'))
        self.assertEqual([(row['source'], row['attendance_status']) for row in rows],
                         [('microsoft-teams', 'present')])
        self.assertNotIn('raw_attendance_status', rows[0])

    def test_register_absent_fills_only_missing_teams_evidence(self):
        filled = self.merged(teams(self.day, 'unmarked'), legacy(self.day, 'absent'))
        self.assertEqual(filled[0]['attendance_status'], 'absent')
        kept = self.merged(teams(self.day, 'absent'), legacy(self.day, 'absent'))
        self.assertEqual(kept[0]['attendance_status'], 'absent')
        self.assertNotIn('raw_attendance_status', kept[0])

    def test_saved_bulk_or_resolved_outcome_is_not_replaced(self):
        rows = self.merged(teams(self.day, 'absent', resolved_attendance_status='absent'),
                           legacy(self.day, 'present'))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['attendance_status'], 'absent')
        rows = self.merged(teams(self.day, 'absent', effective_attendance=0), legacy(self.day, 'present'))
        self.assertEqual(rows[0]['attendance_status'], 'absent')

    def test_unlinked_titles_and_other_modules_keep_existing_behaviour(self):
        other_module = teams(self.day, 'unmarked', module='MOD-OTHER', title='PMI-SP Scheduling Professional')
        for rows in (
            (other_module, legacy(self.day, 'present', 'Ray-Managing Successful Programmes (MSP) Jan 2026')),
            (other_module, legacy(self.day, 'present')),
            (teams(self.day, 'unmarked'), legacy(self.day, 'present', 'Ray | PMP – June 2026(Recorded Sessions)')),
        ):
            with self.subTest(legacy=rows[1]['module_title'], module=rows[0]['module_catalogue_id']):
                merged = self.merged(*rows)
                self.assertEqual(sorted(row['source'] for row in merged), ['kbc-attendance', 'microsoft-teams'])
                self.assertEqual(next(row for row in merged if row['source'] == 'microsoft-teams')['attendance_status'],
                                 'unmarked')

    def test_legacy_on_a_day_without_a_linked_occurrence_is_kept(self):
        rows = self.merged(teams(date(2026, 7, 29), 'absent'), legacy(self.day, 'present'))
        self.assertEqual(sorted(row['source'] for row in rows), ['kbc-attendance', 'microsoft-teams'])

    def test_two_linked_occurrences_on_one_day_are_left_ambiguous(self):
        rows = self.merged(teams(self.day, 'unmarked', 'OCC-1'), teams(self.day, 'unmarked', 'OCC-2'),
                           legacy(self.day, 'present'))
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row['attendance_status'] != 'present' for row in rows if row['source'] == 'microsoft-teams'))
        self.assertEqual(next(row for row in rows if row['source'] == 'kbc-attendance')['legacy_ambiguity'],
                         ['teams:OCC-1', 'teams:OCC-2'])

    def test_register_present_does_not_create_live_session_credit(self):
        component = {'componentId': 'C1', 'moduleId': MODULE, 'type': 'live_session', 'teamsOccurrenceId': 'OCC-1'}
        evidence = {'attendance_report_id': 'REPORT', 'attended_seconds': 60, 'attended': False}
        rows = self.merged(teams(self.day, 'absent', **evidence), legacy(self.day, 'present'))
        self.assertEqual(rows[0]['attendance_status'], 'present')
        self.assertEqual(project_live_credits([component], rows, now=NOW), [])
        verified = self.merged(teams(self.day, 'present', attendance_report_id='REPORT', attended_seconds=7200,
                                     attended=True), legacy(self.day, 'present'))
        self.assertEqual(len(project_live_credits([component], verified, now=NOW)), 1)
