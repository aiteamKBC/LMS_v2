"""Live/recording hour reconciliation with synthetic rows and no database I/O."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

from learner_api import attendance_otjh


class AttendanceHoursTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
        self.start = self.now - timedelta(days=3, hours=2)
        self.end = self.start + timedelta(hours=2)
        self.day = self.start.date().isoformat()
        self.owner = {'id': 1, 'enrolment_id': 11}
        self.card = {'id': 'LIVE', 'module_catalogue_id': 'MODULE',
                     'settings_json': {'sessionDate': self.day}, 'status': 'active'}
        self.lecture = {'learner_profile_id': 1, 'occurrence_id': 'OCC',
                        'module_catalogue_id': 'MODULE', 'module_title': 'Shared delivery',
                        'session_date': self.day, 'live_session_id': 'SERIES', 'session_number': 1,
                        'scheduled_start': self.start, 'scheduled_end': self.end,
                        'attendance_status': 'present'}
        self.saved = {'id': 10, 'learner_id': 1, 'component_ref': 'LIVE', 'module_ref': 'MODULE',
                      'settings_json': self.card['settings_json'], 'activity_type': 'live_session',
                      'kind': 'component', 'accepted': True, 'actual_seconds': 7200,
                      'submitted_at': self.end, 'reporting_month': self.day[:7], 'segments': []}

    def read_facts(self, *, lectures=None, cards=None, records=None, owners=None):
        def read(sql, params):
            if 'FROM curriculum.live_session_learner_attendance' in sql:
                self.assertEqual(list(params), [owner['id'] for owner in (owners or [self.owner])] * 5)
                return [{**row, 'row_kind': 'lecture'} for row in (lectures if lectures is not None else [self.lecture])]
            if 'FROM "Learner".learner_progress_entries p' in sql:
                return records if records is not None else [self.saved]
            if 'FROM curriculum.components' in sql:
                return cards if cards is not None else [self.card]
            self.fail(f'Unexpected read: {sql}')
        with patch.object(attendance_otjh, 'protected_months', return_value={}):
            return attendance_otjh.read_bulk(owners or [self.owner], read, now=self.now)

    def test_original_session_title_requires_unique_owner_date_and_verified_key(self):
        lecture = dict(self.lecture, session_module_title='Previous title')
        saved = dict(self.saved, component_ref='journal:1', settings_json={}, kbc_attendance_key='import',
                     source_payload={'original_source_ref': 'att:import',
                                     'kbc_attendance': {'module': 'Previous title', 'date': self.day}})
        facts = self.read_facts(lectures=[lecture], records=[saved])[1]
        self.assertEqual(attendance_otjh.aggregate_delta(facts, []), 9000 - saved['actual_seconds'])
        other = dict(self.lecture, occurrence_id='OTHER', module_title='Previous title', attendance_status='absent')
        ambiguous = self.read_facts(lectures=[lecture, other], records=[saved])[1]
        self.assertEqual(ambiguous['lectures'][0]['records'], [])
        unverified = self.read_facts(lectures=[lecture], records=[dict(saved, kbc_attendance_key=None)])[1]
        self.assertEqual(unverified['lectures'][0]['records'], [])

    def test_shared_date_card_replaces_saved_time_with_one_live_credit(self):
        original = deepcopy(self.saved)
        facts = self.read_facts()[1]
        result = attendance_otjh.projection([self.saved], facts)
        self.assertEqual(sum(row['actual_seconds'] for row in result), 9000)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['attendance_occurrence_id'], 'OCC')
        self.assertEqual(result[0]['attendance_module_id'], 'MODULE')
        self.assertEqual(facts['lectures'][0]['component_ids'], ['LIVE'])
        self.assertEqual(self.saved, original)

    def test_recording_without_live_presence_retains_entered_seconds_and_date(self):
        saved = {**self.saved, 'actual_seconds': 5280, 'time_tracking_source': 'session:input'}
        facts = self.read_facts(lectures=[{**self.lecture, 'attendance_status': 'absent'}], records=[saved])[1]
        self.assertEqual(attendance_otjh.projection([saved], facts), [saved])

    def test_attendance_without_submission_is_attributed_to_its_live_card(self):
        result = attendance_otjh.projection([], self.read_facts(records=[])[1])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['actual_seconds'], 9000)
        self.assertEqual(result[0]['component_ref'], 'LIVE')

    def test_absent_second_occurrence_makes_date_only_card_ambiguous(self):
        second = {**self.lecture, 'occurrence_id': 'OTHER', 'attendance_status': 'absent',
                  'scheduled_start': self.start + timedelta(hours=3),
                  'scheduled_end': self.end + timedelta(hours=3)}
        facts = self.read_facts(lectures=[self.lecture, second])[1]
        self.assertEqual(facts['lectures'][0]['component_ids'], [])
        self.assertEqual(facts['lectures'][0]['records'], [])

    def test_two_date_only_cards_are_not_guessed(self):
        facts = self.read_facts(cards=[self.card, {**self.card, 'id': 'SECOND'}])[1]
        self.assertEqual(facts['lectures'][0]['component_ids'], [])
        self.assertEqual(facts['lectures'][0]['records'], [])

    def test_explicit_occurrence_remains_authoritative_on_ambiguous_day(self):
        card = {**self.card, 'settings_json': {'teamsOccurrenceId': 'OCC'}}
        saved = {**self.saved, 'settings_json': card['settings_json']}
        facts = self.read_facts(cards=[card], records=[saved], lectures=[
            self.lecture, {**self.lecture, 'occurrence_id': 'SECOND', 'attendance_status': 'absent'}])[1]
        self.assertEqual(attendance_otjh.projection([saved], facts)[0]['actual_seconds'], 9000)

    def test_explicit_other_series_is_not_replaced_by_a_date_match(self):
        card = {**self.card, 'settings_json': {**self.card['settings_json'], 'teamsLiveSessionId': 'OTHER'}}
        facts = self.read_facts(cards=[card], records=[{**self.saved, 'settings_json': card['settings_json']}])[1]
        self.assertEqual(facts['lectures'][0]['records'], [])

    def test_live_presence_replaces_linked_recording_time_once(self):
        recording = {**self.saved, 'id': 12, 'component_ref': 'RECORDING',
                     'activity_type': 'recording_placeholder', 'actual_seconds': 3600,
                     'settings_json': {'linkedLiveSessionComponentId': 'LIVE', 'linkedLiveSessionModuleId': 'MODULE'}}
        facts = self.read_facts(records=[self.saved, recording])[1]
        result = attendance_otjh.projection([self.saved, recording], facts)
        self.assertEqual(sum(row['actual_seconds'] for row in result), 9000)
        self.assertEqual(len(result), 2)

    def test_matching_is_owned_by_learner_and_module(self):
        another = {**self.lecture, 'learner_profile_id': 2, 'attendance_status': 'absent'}
        wrong_module = {**self.card, 'id': 'OTHER_CARD', 'module_catalogue_id': 'OTHER_MODULE'}
        other_record = {**self.saved, 'id': 20, 'learner_id': 2}
        facts = self.read_facts(lectures=[self.lecture, another], cards=[self.card, wrong_module],
                                records=[self.saved, other_record], owners=[self.owner, {'id': 2}])
        self.assertEqual([row['id'] for row in facts[1]['lectures'][0]['records']], [10])
        self.assertEqual(facts[2]['lectures'], [])

    def test_signed_month_reconciles_current_time_but_transfer_snapshot_stays_unchanged(self):
        facts = self.read_facts()[1]
        frozen = {**facts, 'protected': {self.day[:7]: {}}}
        self.assertEqual(attendance_otjh.projection([self.saved], frozen),
                         attendance_otjh.projection([self.saved], facts))
        self.assertEqual(attendance_otjh.projection([self.saved], facts, preserved_record_ids=[10]), [self.saved])

    def test_inactive_date_only_card_does_not_claim_current_attendance(self):
        facts = self.read_facts(cards=[{**self.card, 'status': 'inactive'}])[1]
        self.assertEqual(facts['lectures'][0]['component_ids'], [])
        self.assertEqual(facts['lectures'][0]['records'], [])
