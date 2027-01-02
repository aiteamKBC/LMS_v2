"""Real SQL/rollback tests in a private in-memory SQLite database. No live DB."""
import importlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from curriculum_api.catalogue.tests.parity.composition_test_support import composition_patch

from django.db import DatabaseError
from django.test import SimpleTestCase, RequestFactory
from old_otjh.service import ServiceError
from curriculum_api.reporting.api import learner_activity_status as status
from learner_api.current_learning import project_current


class ActivityStatusTests(SimpleTestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            ATTACH DATABASE ':memory:' AS Audit;
            CREATE TABLE Created_users (id integer primary key);
            CREATE TABLE learners (id integer primary key,enrolment_id integer,programme_id text);
            INSERT INTO Created_users VALUES (91);
            INSERT INTO learners VALUES (1,91,NULL);
            CREATE TABLE modules (module_catalogue_id text primary key,title text);
            INSERT INTO modules VALUES ('MOD-1','Module');
            CREATE TABLE learner_progress_entries (
                id integer primary key autoincrement,learner_id integer,enrolment_id integer,
                entry_order integer,kind text,module_ref text,module_title text,week_ref text,
                component_ref text,curriculum_component_ref text,component_title text,component_type text,expected_otjh numeric,
                actual_seconds integer,actual_basis text,reporting_started_at timestamp,
                reporting_ended_at timestamp,reporting_month text,reporting_timestamp_label text,
                source_system text,canonical_activity_key text,component_link_source text,
                component_link_status text,accepted boolean,deleted_at timestamp,
                submitted_at timestamp,passed boolean,feedback text,ssot_updated_at timestamp,source_payload text,
                feed_kind text,feed_action text,feed_title text,time_tracking_source text,time_tracking_session_ref text,
                time_tracking_calculation text,claimed_seconds integer,curriculum_component_fk text
            );
            CREATE TABLE live_sessions (id text,module_catalogue_id text,status text);
            CREATE TABLE live_session_occurrences (id text,live_session_id text,scheduled_start text,scheduled_end text,status text);
            CREATE TABLE live_session_learner_attendance (occurrence_id text,learner_profile_id integer,attendance_status text);
            CREATE TABLE live_session_attendance (occurrence_id text,email text,total_attendance_seconds integer);
            CREATE TABLE learner_monthly_targets(id integer primary key,learner_id bigint,report_month text,month_status text,
                programme_profile_id text default '',programme_id text,updated_at text default '2026-01-01',
                UNIQUE(learner_id,report_month));
            CREATE TABLE learner_monthly_signatures (learner_id integer,report_month text,review_confirmed boolean,
                signer_role text default 'learner',source_system text default 'lms',source_ref text default 'lms-monthly:synthetic',
                monthly_target_id integer,programme_key text default 'lms:91');
            CREATE TABLE manual_month_finalization_events (id integer,learner_id integer,report_month text,event_type text);
            CREATE TABLE monthly_audit_signoffs (learner_id text,report_month text,review_confirmed boolean);
            CREATE TABLE Audit.monthly_audit_signoffs (learner_id text,report_month text,review_confirmed boolean);
        ''')
        migration = importlib.import_module('curriculum_api.migrations.0070_learner_activity_display_overrides')
        wrapper = SimpleNamespace(vendor='sqlite', cursor=lambda: self.db)
        # Migration uses a cursor context manager; sqlite cursors do not.
        class CursorContext:
            def __enter__(inner): return self.db.cursor()
            def __exit__(inner, *args): pass
        migration.provision(None, SimpleNamespace(connection=SimpleNamespace(vendor='sqlite', cursor=CursorContext)))
        self.db.commit()
        self.owner = {'id': 1, 'enrolment_id': 91, 'start_date': '2026-01-01', 'end_date': '2026-12-31', 'aptem_id': 100}
        self.component = {'id': 'c1', 'type': 'reading', 'title': 'Synthetic reading', 'week_id': 'w1', 'expected_otjh': 1}
        self.actor = SimpleNamespace(id=7, email='coach@example.com')
        self.patches = [
            patch.object(status, 'connection', wrapper),
            patch.object(status, 'query', self.query),
            patch.object(status.schema_gate, 'require_tables'),
            patch.object(status, 'resolve', return_value=(self.owner, {'title': 'Module', 'module_catalogue_id': 'MOD-1'}, self.component)),
            patch.object(status.transaction, 'atomic', side_effect=lambda: self.db),
            patch('learner_api.working_hours_holidays.component_holiday_ranges', return_value=[]),
            composition_patch('curriculum_api.views.invalidate_curriculum_cache'),
        ]
        for item in self.patches: item.start()
        self.addCleanup(lambda: [item.stop() for item in reversed(self.patches)])
        self.addCleanup(self.db.close)

    def query(self, sql, params=()):
        values = [json.dumps(value) if isinstance(value, (list,tuple)) else int(value) if type(value) is bool else value for value in params]
        # PostgreSQL's month-state read, expressed in SQLite's equivalent
        # array/boolean syntax. This fixture has one target per owner/month,
        # enforced above, so DISTINCT ON and DISTINCT select the same row.
        sql = sql.replace('SELECT unnest(%s::text[]) AS report_month', 'SELECT value AS report_month FROM json_each(%s)')
        sql = sql.replace('DISTINCT ON (report_month)', 'DISTINCT').replace('bool_or(', 'max(')
        sql = re.sub(r'=\s*ANY\(%s\)', ' IN (SELECT value FROM json_each(%s))', sql)
        sql = sql.replace('IS NOT DISTINCT FROM', 'IS').replace('IS DISTINCT FROM', 'IS NOT').replace('::text', '')
        cursor = self.db.execute(sql.replace('%s', '?'), values)
        rows = [dict(row) for row in cursor.fetchall()] if cursor.description else []
        for row in rows:
            if 'accepted' in row and row['accepted'] is not None: row['accepted'] = bool(row['accepted'])
        return rows

    def payload(self, target='completed'):
        records = status.load_records([1], ['c1'])
        override = self.query('SELECT * FROM learner_activity_display_overrides WHERE learner_id=1 AND component_id=\'c1\'')
        state = status.facts(records, override[0] if override else None)
        result = {'displayStatus': target, 'expectedRevision': state['revision'], 'snapshotHash': state['snapshotHash'], 'reason': 'Staff reviewed the activity.'}
        if target == 'completed': result.update(durationSeconds=3617, startedAt='2026-10-01T10:04:13+01:00')
        return result

    def save(self, payload): return status.save(self.actor, 'MOD-1', 1, 'c1', payload)

    def test_completed_creates_declared_hours_once_and_reload_keeps_status(self):
        state = self.save(self.payload())
        self.assertEqual(state['revision'], 1)
        self.assertEqual(state['displayStatus'], 'completed')
        rows = self.query('SELECT * FROM learner_progress_entries')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['actual_seconds'], 3617)
        self.assertEqual(rows[0]['actual_basis'], 'staff:module-progress')
        self.assertIsNone(rows[0]['passed'])
        self.assertIsNone(rows[0]['submitted_at'])
        self.assertEqual((datetime.fromisoformat(rows[0]['reporting_ended_at']) - datetime.fromisoformat(rows[0]['reporting_started_at'])).total_seconds(), 3617)
        self.save(self.payload())
        self.assertEqual(len(self.query('SELECT * FROM learner_progress_entries')), 1)

    def test_input_saves_only_date_and_duration_without_fabricated_times_or_a_reason_prompt(self):
        payload=self.payload()
        del payload['startedAt']; del payload['reason']
        payload.update(timeEntryMode='input',activityDate='2026-10-01')
        state=self.save(payload)
        row=self.query('SELECT * FROM learner_progress_entries')[0]
        self.assertEqual(row['reporting_month'],'2026-10')
        self.assertEqual(row['reporting_timestamp_label'],'Input')
        self.assertIsNone(row['reporting_started_at']); self.assertIsNone(row['reporting_ended_at'])
        self.assertEqual(state['activityDate'],'2026-10-01'); self.assertEqual(state['timeEntryMode'],'input')
        self.assertEqual(row['actual_seconds'],3617)
        state=self.save(self.payload('not_started'))
        self.assertEqual(state['activityDate'],'2026-10-01')
        self.assertEqual(self.query('SELECT * FROM learner_progress_entries')[0],row)
        audit=self.query('SELECT reason,actor_id FROM learner_activity_display_audit ORDER BY revision')[0]
        self.assertEqual(audit['actor_id'],7); self.assertIn('input time entry',audit['reason'])

    def test_changing_to_input_clears_only_reporting_times_and_preserves_original_source_and_evidence_fields(self):
        self.save(self.payload())
        self.db.execute('UPDATE learner_progress_entries SET source_payload=?,submitted_at=?,feedback=?', [json.dumps({'evidence_id':'e1','original_date':'2026-09-20'}),'2026-10-01T10:00:00Z','Existing feedback'])
        self.db.commit()
        payload=self.payload(); del payload['startedAt']
        payload.update(timeEntryMode='input',activityDate='2026-10-02')
        self.save(payload)
        row=self.query('SELECT * FROM learner_progress_entries')[0]
        self.assertIsNone(row['reporting_started_at']); self.assertIsNone(row['reporting_ended_at'])
        metadata=json.loads(row['source_payload'])
        self.assertEqual(metadata['evidence_id'],'e1'); self.assertEqual(metadata['original_date'],'2026-09-20')
        self.assertEqual(row['submitted_at'],'2026-10-01T10:00:00Z'); self.assertEqual(row['feedback'],'Existing feedback')

    def test_input_refuses_invalid_dates_clocks_signed_months_and_extra_not_started_fields(self):
        base=self.payload(); del base['startedAt']; base['timeEntryMode']='input'
        for day in ('2026-02-30','2026-10-03','2027-01-01',None):
            with self.assertRaises(ServiceError): self.save({**base,'activityDate':day})
        with self.assertRaises(ServiceError): self.save({**base,'activityDate':'2026-10-01','startedAt':'2026-10-01T10:00:00Z'})
        with self.assertRaises(ServiceError): self.save({**self.payload('not_started'),'activityDate':'2026-10-01'})
        self.db.execute("INSERT INTO learner_monthly_signatures (learner_id,report_month,review_confirmed) VALUES (1,'2026-10',true)");self.db.commit()
        with self.assertRaises(ServiceError) as error: self.save({**base,'activityDate':'2026-10-01'})
        self.assertEqual(error.exception.code,'month_signed')

    def test_not_started_preserves_hours_and_all_original_progress_and_other_learner(self):
        self.save(self.payload())
        self.db.execute("INSERT INTO learner_progress_entries (learner_id,entry_order,component_ref,actual_seconds,accepted) VALUES (2,1,'c1',800,true)")
        self.db.commit()
        before = self.query('SELECT * FROM learner_progress_entries ORDER BY id')
        state = self.save(self.payload('not_started'))
        self.assertEqual(state['displayStatus'], 'not_started')
        self.assertEqual(self.query('SELECT * FROM learner_progress_entries ORDER BY id'), before)
        self.assertAlmostEqual(state['acceptedOtjh'], 3617 / 3600)
        audit = self.query('SELECT * FROM learner_activity_display_audit ORDER BY revision')
        self.assertEqual(len(audit), 2)
        self.assertEqual(audit[1]['actor_id'], 7)
        self.assertEqual(json.loads(audit[1]['before_snapshot'])['progress'], json.loads(audit[1]['after_snapshot'])['progress'])

    def test_existing_unaccepted_result_and_feedback_are_preserved(self):
        self.db.execute("INSERT INTO learner_progress_entries (learner_id,entry_order,component_ref,component_type,actual_seconds,accepted,passed,feedback,reporting_month) VALUES (1,1,'c1','quiz',700,false,false,'Original feedback','2026-10')")
        self.db.commit()
        self.save(self.payload())
        row = self.query('SELECT * FROM learner_progress_entries')[0]
        self.assertFalse(row['accepted'])
        self.assertEqual(row['passed'], 0)
        self.assertEqual(row['feedback'], 'Original feedback')

    def test_stale_override_or_progress_cannot_overwrite(self):
        stale = self.payload()
        self.save(stale)
        with self.assertRaises(ServiceError) as failure: self.save(stale)
        self.assertEqual(failure.exception.code, 'record_changed')
        fresh = self.payload()
        self.db.execute('UPDATE learner_progress_entries SET feedback=\'Concurrent edit\''); self.db.commit()
        with self.assertRaises(ServiceError): self.save(fresh)
        self.assertEqual(len(self.query('SELECT * FROM learner_activity_display_audit')), 1)

    def test_audit_failure_rolls_back_both_progress_and_override(self):
        original = status.query
        def fail(sql, params=()):
            if 'INSERT INTO "learner_activity_display_audit"' in sql: raise DatabaseError('Audit unavailable')
            return original(sql, params)
        payload = self.payload()
        with patch.object(status, 'query', side_effect=fail), self.assertRaises(DatabaseError): self.save(payload)
        self.assertEqual(self.query('SELECT * FROM learner_progress_entries'), [])
        self.assertEqual(self.query('SELECT * FROM learner_activity_display_overrides'), [])

    def test_signed_locked_and_finalized_months_refuse_hours_but_status_reset_is_safe(self):
        self.save(self.payload())
        self.db.execute("INSERT INTO learner_monthly_signatures (learner_id,report_month,review_confirmed) VALUES (1,'2026-10',true)"); self.db.commit()
        with self.assertRaises(ServiceError) as error: self.save(self.payload())
        self.assertEqual(error.exception.code, 'month_signed')
        self.save(self.payload('not_started'))
        self.db.execute('DELETE FROM learner_monthly_signatures')
        self.db.execute("INSERT INTO learner_monthly_targets (learner_id,report_month,month_status) VALUES (1,'2026-10','locked')"); self.db.commit()
        with self.assertRaises(ServiceError) as error: self.save(self.payload())
        self.assertEqual(error.exception.code, 'month_locked')
        self.db.execute('DELETE FROM learner_monthly_targets')
        self.db.execute("INSERT INTO manual_month_finalization_events VALUES (1,1,'2026-10','finalized')"); self.db.commit()
        with self.assertRaises(ServiceError) as error: self.save(self.payload())
        self.assertEqual(error.exception.code, 'month_finalized')

    def test_attendance_holiday_invalid_duration_and_month_move_are_rejected(self):
        self.component['type'] = 'live_session'
        with self.assertRaises(ServiceError): self.save(self.payload())
        self.component['type'] = 'reading'
        for duration in (0, -1, 28801, True, 1.5):
            with self.assertRaises(ServiceError): self.save({**self.payload(), 'durationSeconds': duration})
        with patch('learner_api.working_hours_holidays.component_holiday_ranges', return_value=[{'start':'2026-10-01','end':'2026-10-01'}]), self.assertRaises(ServiceError): self.save(self.payload())
        self.save(self.payload())
        with self.assertRaises(ServiceError) as error: self.save({**self.payload(), 'startedAt':'2026-09-01T10:04:13+01:00'})
        self.assertEqual(error.exception.code, 'month_change')

    def test_permissions_require_actual_curriculum_grant_or_owned_coach_tutor(self):
        for grants, coach, tutor, expected in (
            ({'curriculum'}, '', '', True), ({'super-admin'}, '', '', True),
            ({'coach'}, 'coach@example.com', '', True), ({'coach'}, 'someone@example.com', '', False),
            ({'tutor'}, '', 'coach@example.com', True), ({'tutor'}, '', 'someone@example.com', False),
            (set(), 'coach@example.com', 'coach@example.com', False),
        ):
            with patch.object(status, '_accesses_of', return_value=grants):
                self.assertEqual(status.allowed(self.actor, {'coach_email': coach}, {'tutor_email': tutor}), expected)

    def test_bst_gmt_and_programme_boundaries(self):
        summer = status.interval({'durationSeconds': 1800, 'startedAt': '2026-07-01T09:00:00+01:00'}, self.owner)
        winter = status.interval({'durationSeconds': 1800, 'startedAt': '2026-01-02T09:00:00+00:00'}, self.owner)
        self.assertEqual(summer[1].astimezone(timezone.utc).hour, 8)
        self.assertEqual(winter[1].astimezone(timezone.utc).hour, 9)
        with self.assertRaises(ServiceError): status.interval({'durationSeconds': 1800, 'startedAt': '2025-12-31T10:00:00Z'}, self.owner)

    def test_early_activity_keeps_the_uk_clock_for_bst_gmt_and_overseas_offsets(self):
        for start, utc_hour in (
            ('2026-01-02T08:00:00+00:00', 8),
            ('2026-07-01T08:00:00+01:00', 7),
            ('2026-01-02T10:00:00+02:00', 8),
            ('2026-07-01T10:00:00+03:00', 7),
        ):
            with self.subTest(start=start):
                seconds, begin, end, month = status.interval({'durationSeconds': 1800, 'startedAt': start}, self.owner)
                self.assertEqual(seconds, 1800)
                self.assertEqual(begin.astimezone(status.UK).hour, 8)
                self.assertEqual(begin.astimezone(timezone.utc).hour, utc_hour)
                self.assertEqual((end - begin).total_seconds(), 1800)
                self.assertEqual(month, start[:7])

    def test_early_time_edit_keeps_raw_evidence_and_the_original_audit_snapshot(self):
        self.save(self.payload())
        self.db.execute('UPDATE learner_progress_entries SET source_payload=?,submitted_at=?,feedback=?',
                        [json.dumps({'evidence_id': 'e1'}), '2026-10-01T09:04:13Z', 'Existing feedback'])
        self.db.commit()
        before = self.query('SELECT * FROM learner_progress_entries')[0]
        self.save({**self.payload(), 'durationSeconds': 1800, 'startedAt': '2026-10-01T08:15:00+01:00'})
        after = self.query('SELECT * FROM learner_progress_entries')[0]
        self.assertEqual(after['id'], before['id'])
        self.assertEqual(after['actual_seconds'], 1800)
        self.assertEqual(datetime.fromisoformat(after['reporting_started_at']).astimezone(status.UK).strftime('%H:%M'), '08:15')
        self.assertEqual(after['submitted_at'], before['submitted_at'])
        self.assertEqual(after['feedback'], before['feedback'])
        self.assertEqual(json.loads(after['source_payload'])['evidence_id'], 'e1')
        snapshot = json.loads(self.query('SELECT before_snapshot FROM learner_activity_display_audit WHERE revision=2')[0]['before_snapshot'])
        self.assertEqual(snapshot['progress'][0]['reporting_started_at'], before['reporting_started_at'])

    def test_manual_activity_rejects_before_opening_and_after_closing_in_uk_time(self):
        for start, seconds in (
            ('2026-01-02T07:59:59+00:00', 1800),
            ('2026-07-01T06:59:59+00:00', 1800),
            ('2026-01-02T17:00:00+00:00', 1),
            ('2026-07-01T16:59:00+01:00', 120),
        ):
            with self.subTest(start=start), self.assertRaises(ServiceError):
                status.interval({'durationSeconds': seconds, 'startedAt': start}, self.owner)
        result = status.interval({'durationSeconds': 60, 'startedAt': '2026-01-02T16:59:00+00:00'}, self.owner)
        self.assertEqual(result[2].astimezone(status.UK).strftime('%H:%M:%S'), '17:00:00')

    def test_manual_allocation_suppresses_only_its_native_retry_hours(self):
        at = datetime(2026, 1, 2, 10, tzinfo=timezone.utc)
        native = {'id': 1, 'learner_id': 1, 'component_ref': 'c1', 'component_link_source': 'direct', 'kind': 'component', 'submitted_at': at, 'time_taken':'10:00', 'accepted':True}
        manual = {**native, 'id': 2, 'source_system':'staff', 'actual_seconds': 1800, 'actual_basis':'staff:module-progress'}
        other = {**native, 'id':3, 'component_ref':'c2'}
        result = project_current([native, manual, other], {})
        self.assertEqual([row['id'] for row in result], [2, 3])
        self.assertEqual(native['time_taken'], '10:00')

    def test_missing_duration_stays_unrecorded_but_does_not_hide_the_recorded_total(self):
        raw = {'id': 1, 'learner_id': 1, 'component_ref': 'c1', 'component_link_source': 'direct', 'kind':'component',
               'submitted_at': datetime(2026, 1, 2, 10, tzinfo=timezone.utc), 'accepted': True}
        state = status.facts([raw])
        self.assertIsNone(state['actualOtjh'])
        self.assertEqual(state['acceptedOtjh'], 0)
        self.assertEqual(state['unallocatedAcceptedRecords'], 1)
        self.assertIsNone(state['startedAt'])

    def test_known_accepted_allocations_survive_missing_time_and_ignore_unaccepted_time(self):
        records = [
            {'id': 1, 'accepted': True, 'actual_seconds': 1800},
            {'id': 2, 'accepted': True, 'actual_seconds': None, 'claimed_seconds': 7200, 'expected_otjh': 4},
            {'id': 3, 'accepted': True, 'actual_seconds': 900},
            {'id': 4, 'accepted': False, 'actual_seconds': 36000},
            {'id': 5, 'accepted': None, 'actual_seconds': None},
        ]
        state = status.facts(records)
        self.assertEqual(state['acceptedOtjh'], 0.75)
        self.assertEqual(state['unallocatedAcceptedRecords'], 1)
        self.assertEqual(state['actualOtjh'], 0.5)  # editing still selects a single allocation
        earlier = status.earlier_progress(records, set())
        self.assertEqual(earlier['earlierOtjh'], 0.75)
        self.assertEqual(earlier['unallocatedAcceptedRecords'], 1)

    def native_timer(self, **values):
        return {'id': 1, 'learner_id': 1, 'component_ref': 'c1', 'kind': 'component',
                'component_link_source': 'direct', 'accepted': True, 'actual_seconds': None,
                'verified_seconds': 1800, 'submitted_at': '2026-10-01T10:00:00Z', **values}

    def test_verified_native_time_is_read_from_the_ledger_without_mutating_it(self):
        row = self.native_timer(claimed_seconds=7200, expected_otjh=10)
        original = dict(row)
        state = status.facts([row])
        self.assertEqual((state['actualOtjh'], state['acceptedOtjh']), (0.5, 0.5))
        self.assertEqual(state['hoursSource'], 'learner_progress_entries.verified_seconds')
        self.assertEqual(state['unallocatedAcceptedRecords'], 0)
        self.assertIsNone(state['startedAt'])
        self.assertIsNone(state['endedAt'])
        self.assertEqual(row, original)
        self.assertEqual(state['snapshotHash'], status.digest([original]))

    def test_selected_input_and_timer_time_match_the_learner_without_changing_evidence(self):
        for mode, selected, verified in [('input', 7200, 35), ('input', 0, 35),
                                         ('input', 3600, None), ('timer', 3600, 120)]:
            with self.subTest(mode=mode, selected=selected):
                row = self.native_timer(time_tracking_source=f'signed_session:{mode}',
                                        claimed_seconds=selected, verified_seconds=verified, expected_otjh=10)
                original = dict(row)
                state = status.facts([row])
                self.assertEqual((state['actualOtjh'], state['acceptedOtjh']), (selected / 3600,) * 2)
                self.assertEqual(state['hoursSource'], 'learner_progress_entries.claimed_seconds')
                self.assertEqual(state['unallocatedAcceptedRecords'], 0)
                self.assertEqual(row, original)
                self.assertEqual(state['snapshotHash'], status.digest([original]))

    def test_selected_input_does_not_replace_stored_allocations_or_accept_ineligible_records(self):
        row = self.native_timer(time_tracking_source='signed_session:input', claimed_seconds=7200)
        for seconds in (0, 900):
            with self.subTest(seconds=seconds):
                saved = {**row, 'actual_seconds': seconds, 'actual_basis': 'staff:module-progress'}
                state = status.facts([saved, {**row, 'id': 2}])
                self.assertEqual(state['acceptedOtjh'], seconds / 3600)
                self.assertEqual(state['hoursSource'], 'learner_progress_entries.actual_seconds')
        for changes in ({'source_system': 'import'}, {'accepted': False}, {'submitted_at': None},
                        {'component_link_source': 'unresolved'}):
            with self.subTest(changes=changes):
                self.assertEqual(status.facts([{**row, **changes}])['acceptedOtjh'], 0)

    def test_invalid_selected_time_uses_only_valid_verified_time_and_never_planned_hours(self):
        for invalid in (None, -1, float('nan'), float('inf'), 'invalid'):
            row = self.native_timer(time_tracking_source='signed_session:input', claimed_seconds=invalid,
                                    expected_otjh=10)
            with self.subTest(invalid=invalid):
                self.assertEqual(status.facts([row])['acceptedOtjh'], .5)
                self.assertIsNone(status.facts([{**row, 'verified_seconds': None}])['actualOtjh'])

    def test_selected_retry_decisions_use_the_saved_choice_once(self):
        old = self.native_timer(time_tracking_source='signed_session:input', claimed_seconds=3600,
                                verified_seconds=60)
        for choice, seconds in [('add', 4500), ('correct', 900), ('keep', 3600), ('retry', 3600)]:
            with self.subTest(choice=choice):
                new = {**old, 'id': 2, 'claimed_seconds': 900, 'verified_seconds': 30,
                       'submitted_at': '2026-10-02T10:00:00Z', 'source_payload': {'retakeTimeChoice': choice}}
                state = status.facts([old, new])
                self.assertEqual(state['acceptedOtjh'], seconds / 3600)
                self.assertEqual(old['actual_seconds'], None)
                self.assertEqual(new['actual_seconds'], None)

    def test_selected_hours_update_current_summary_and_keep_history_and_other_learner_separate(self):
        current = self.native_timer(time_tracking_source='signed_session:input', claimed_seconds=7200, verified_seconds=35)
        rows = [current, self.native_timer(id=2, component_ref='old-c1', actual_seconds=600),
                self.native_timer(id=3, learner_id=2, verified_seconds=900)]
        # The canonical shared hour reader requires an explicit module identity;
        # this fixture represents records loaded for this module, including history.
        for row in rows:
            row['module_ref'] = 'MOD-1'
        payload = {'identifier': 'MOD-1', 'otjhAchievement': {'learners': [
            {'learnerId': 1, 'plannedOtjh': 10}, {'learnerId': 2, 'plannedOtjh': 10}]},
            'learnerActivityPlan': [{'learnerId': learner, 'componentId': 'c1', 'componentType': 'reading'} for learner in (1, 2)]}
        def canonical_reads(sql, params=()):
            if sql.lstrip().startswith('WITH selected AS'): return rows
            if 'SELECT c.id,c.type,c.settings_json' in sql:
                return [{'id':'c1','type':'reading','settings_json':{}}]
            if 'SELECT id,enrolment_id,aptem_id,learner_type' in sql:
                return [{'id': ident, 'enrolment_id':90+ident, 'learner_type':'commercial'} for ident in (1,2)]
            return []
        with patch.object(status, 'load_records', return_value=rows), patch.object(status, 'query', side_effect=canonical_reads) as read, \
             patch('learner_api.attendance_otjh.protected_months', return_value={}) as protection:
            status.enrich(payload, None)
        # The batched protection reader must cover both assigned learners.
        protection.assert_called_once_with([1, 2], read, status.table)
        self.assertEqual(payload['learnerActivityPlan'][0]['logState']['acceptedOtjh'], 2)
        # Whole-module totals include retained work; current work remains 2h/.25h.
        for row, expected_seconds in zip(payload['moduleProgressOtjh']['learners'], (7200, 900), strict=True):
            self.assertAlmostEqual((row['achievedOtjh'] - row['historicalOtjh']) * 3600, expected_seconds)
        self.assertAlmostEqual(payload['moduleProgressOtjh']['achievedTotal'], 2.25 + 600 / 3600)
        self.assertEqual(payload['moduleProgressOtjh']['historicalTotal'], 600 / 3600)
        self.assertIsNone(current['actual_seconds'])

    def test_closed_months_keep_previous_hour_projection_for_current_and_declared_month(self):
        for dates in ({'reporting_month': '2026-09'}, {'declared_completed_at': '2026-09-30T12:00:00Z'},
                      {'submitted_at': '2026-09-30T12:00:00Z', 'reporting_month': '2026-09'}):
            row = self.native_timer(time_tracking_source='signed_session:input', claimed_seconds=7200, **dates)
            with self.subTest(dates=dates):
                hours = status.recorded_hour_rows([row], protected={1: {'2026-09': {}}})
                self.assertEqual(status.facts([row], hour_rows=hours)['acceptedOtjh'], .5)
                self.assertEqual(status.facts([row])['acceptedOtjh'], 2)

    def test_stored_zero_and_manual_corrections_override_verified_retry_time(self):
        for seconds in (0, 900):
            stored = self.native_timer(actual_seconds=seconds, actual_basis='staff:module-progress')
            retry = self.native_timer(id=2, verified_seconds=7200)
            state = status.facts([stored, retry])
            self.assertEqual(state['acceptedOtjh'], seconds / 3600)
            self.assertEqual(state['progressId'], 1)
            self.assertEqual(state['hoursSource'], 'learner_progress_entries.actual_seconds')
            self.assertEqual(state['unallocatedAcceptedRecords'], 0)

    def test_native_retries_count_once_and_do_not_cross_learner_or_activity_boundaries(self):
        rows = [self.native_timer(), self.native_timer(id=2, verified_seconds=900),
                self.native_timer(id=3, component_ref='c2', verified_seconds=600),
                self.native_timer(id=4, learner_id=2, verified_seconds=3600)]
        projected = status.recorded_hour_rows(rows)
        self.assertEqual({row['id'] for row in projected}, {1, 3, 4})
        self.assertAlmostEqual(status.earlier_progress(rows, set())['earlierOtjh'], 6000 / 3600)

    def test_retained_reference_suppresses_native_time_even_on_another_component(self):
        native = self.native_timer()
        retained = self.native_timer(id=2, component_ref='old-c1', source_system='retained',
                                    actual_seconds=1200, source_payload={'original_source_ref': 'progress:1'})
        projected = status.recorded_hour_rows([native, retained])
        self.assertEqual([row['id'] for row in projected], [2])
        self.assertEqual(status.earlier_progress([native, retained], set())['earlierOtjh'], 1200 / 3600)

    def test_unverified_imported_unsubmitted_and_unaccepted_rows_do_not_acquire_hours(self):
        for changes in ({'verified_seconds': None}, {'verified_seconds': -1}, {'verified_seconds': float('nan')},
                        {'verified_seconds': float('inf')}, {'verified_seconds': 'invalid'},
                        {'source_system': 'import'}, {'submitted_at': None},
                        {'accepted': False}, {'component_link_source': 'unresolved'}):
            with self.subTest(changes=changes):
                state = status.facts([self.native_timer(claimed_seconds=7200, expected_otjh=10, **changes)])
                self.assertEqual(state['acceptedOtjh'], 0)
                self.assertIsNone(state['actualOtjh'])

    def test_enrichment_keeps_retained_hours_when_the_original_native_time_is_suppressed(self):
        rows = [self.native_timer(canonical_activity_key='same-work'),
                self.native_timer(id=2, component_ref='old-c1', source_system='retained', actual_seconds=900,
                                  canonical_activity_key='same-work', source_payload={'original_source_ref': 'progress:1'}),
                self.native_timer(id=3, learner_id=2)]
        payload = {'identifier': 'MOD-1', 'otjhAchievement': {'learners': [
            {'learnerId': 1, 'plannedOtjh': 10}, {'learnerId': 2, 'plannedOtjh': 10}]},
            'learnerActivityPlan': [{'learnerId': learner, 'componentId': 'c1', 'componentType': 'reading'} for learner in (1, 2)]}
        with patch.object(status, 'load_records', return_value=rows), patch.object(status, 'query', return_value=[]):
            status.enrich(payload, None)
        # Current-only percentages, with retained hours reported separately.
        self.assertEqual(payload['activityLogOtjh']['achievedTotal'], 0.5)
        self.assertEqual(payload['activityLogOtjh']['historicalTotal'], 0.25)
        self.assertEqual([row['achievedOtjh'] for row in payload['activityLogOtjh']['learners']], [0, 0.5])
        self.assertEqual(payload['activityLogOtjh']['unallocatedAcceptedRecords'], 0)
        self.assertEqual(payload['activityLogProgress']['learners'][0]['earlierOtjh'], 0.25)

    def test_missing_current_and_earlier_allocations_do_not_erase_other_learners_hours(self):
        self.db.executemany('''INSERT INTO learner_progress_entries
            (learner_id,component_ref,module_ref,actual_seconds,accepted,deleted_at)
            VALUES (?,?,?,?,?,?)''', [
                (1, 'c1', 'MOD-1', 3600, True, None),
                (1, 'c1', 'MOD-1', None, True, None),
                (1, 'old-c1', 'MOD-1', 1800, True, None),
                (1, 'old-c2', 'MOD-1', None, True, None),
                (1, 'c1', 'MOD-1', 36000, False, None),
                (1, 'c1', 'MOD-1', 36000, True, '2026-10-01'),
                (1, 'other', 'MOD-2', 36000, True, None),
                (2, 'c1', 'MOD-1', 7200, True, None),
                (3, 'c1', 'MOD-1', 36000, True, None),
            ])
        self.db.commit()
        payload = {'identifier': 'MOD-1', 'otjhAchievement': {'learners': [
            {'learnerId': 1, 'plannedOtjh': 10}, {'learnerId': 2, 'plannedOtjh': 10}]},
            'learnerActivityPlan': [{'learnerId': learner, 'componentId': 'c1', 'componentType': 'reading'} for learner in (1, 2)]}
        read = status.query
        def scoped_read(sql, params=()):
            return read(sql, params) if 'learner_progress_entries' in sql else []
        with patch.object(status, 'query', side_effect=scoped_read):
            status.enrich(payload, None)
        summary = payload['activityLogOtjh']
        self.assertEqual(summary['achievedTotal'], 3)
        self.assertEqual(summary['historicalTotal'], 0.5)
        self.assertEqual(summary['historicalUnallocatedRecords'], 1)
        self.assertEqual(summary['unallocatedAcceptedRecords'], 1)
        self.assertEqual([(row['achievedOtjh'], row['unallocatedAcceptedRecords'])
                          for row in summary['learners']], [(1, 1), (2, 0)])
        self.assertEqual(len(self.query('SELECT * FROM learner_progress_entries')), 9)

    def test_enrichment_queries_are_bounded_and_unstarted_rows_and_log_totals_remain_consistent(self):
        payload = {'identifier':'MOD-1', 'otjhAchievement':{'learners':[{'learnerId':1,'plannedOtjh':100}]},
            'learnerActivityPlan':[{'learnerId':1,'componentId':f'c{i}','componentType':'reading'} for i in range(100)]}
        def bulk(sql, params=()):
            if sql.lstrip().startswith('WITH selected AS'): return []
            if "SELECT 'protected' AS row_kind" in sql: return []
            if 'learner_progress_entries' in sql: return [{'id':1,'learner_id':1,'component_ref':'c0','actual_seconds':3600,'accepted':True}]
            if 'learner_activity_display_overrides' in sql: return [{'learner_id':1,'component_id':'c0','revision':1,'display_status':'not_started'}]
            if 'learners' in sql: return [{'id':1,'coach_email':'coach@example.com'}]
            if 'modules' in sql: return [{'tutor_email':''}]
            return []
        with patch.object(status,'query',side_effect=bulk) as read, patch.object(status,'_accesses_of',return_value={'curriculum'}) as grants:
            status.enrich(payload,self.actor)
        # Components, canonical hour facts and attendance are three additional
        # shared reads. Their number must not grow with the activity count.
        self.assertEqual(read.call_count,7)
        single = {**payload, 'learnerActivityPlan':[dict(payload['learnerActivityPlan'][0])]}
        with patch.object(status,'query',side_effect=bulk) as single_read, patch.object(status,'_accesses_of',return_value={'curriculum'}):
            status.enrich(single,self.actor)
        self.assertEqual(single_read.call_count,read.call_count)
        self.assertEqual(grants.call_count,1)
        self.assertEqual(len(payload['learnerActivityPlan']),100)
        self.assertEqual(payload['learnerActivityPlan'][0]['displayStatus'],'not_started')
        self.assertEqual(payload['learnerActivityPlan'][1]['calculatedStatus'],'not_started')
        self.assertEqual(payload['activityLogOtjh']['achievedTotal'],1)

    def test_enrichment_uses_completed_ledger_record_instead_of_stale_unstarted_trace(self):
        payload = {'identifier': 'MOD-1', 'otjhAchievement': {'learners': [{'learnerId': 1, 'plannedOtjh': 1}]},
                   'learnerActivityPlan': [{'learnerId': 1, 'componentId': 'c1', 'componentType': 'reading',
                                            'calculatedStatus': 'not_started'}]}
        rows = [{'id': 1, 'learner_id': 1, 'component_ref': 'old-c1', 'curriculum_component_ref': 'c1',
                 'actual_seconds': 1800, 'accepted': True}]
        with patch.object(status, 'load_records', return_value=rows), patch.object(status, 'query', return_value=[]):
            status.enrich(payload, None)
        self.assertEqual(payload['learnerActivityPlan'][0]['calculatedStatus'], 'completed')
        self.assertEqual(payload['activityLogProgress']['completedActivities'], 1)
        self.assertEqual(payload['activityLogOtjh']['achievedTotal'], 0.5)

    def test_enrichment_does_not_keep_stale_completed_trace_when_ledger_has_no_completion(self):
        payload = {'identifier': 'MOD-1', 'otjhAchievement': {'learners': [{'learnerId': 1, 'plannedOtjh': 1}]},
                   'learnerActivityPlan': [{'learnerId': 1, 'componentId': 'c1', 'componentType': 'reading',
                                            'calculatedStatus': 'completed'}]}
        with patch.object(status, 'load_records', return_value=[]), patch.object(status, 'query', return_value=[]):
            status.enrich(payload, None)
        self.assertEqual(payload['learnerActivityPlan'][0]['displayStatus'], 'not_started')
        self.assertEqual(payload['activityLogProgress']['completedActivities'], 0)

    def test_module_read_ignores_deleted_and_feed_rows_and_resolves_blank_corrected_reference(self):
        self.query('''INSERT INTO learner_progress_entries
            (learner_id,component_ref,curriculum_component_ref,kind,accepted,actual_seconds)
            VALUES (1,'c1','','component',true,1800)''')
        self.query('''INSERT INTO learner_progress_entries
            (learner_id,component_ref,kind,accepted,actual_seconds,deleted_at)
            VALUES (1,'c1','component',true,3600,'2026-10-01')''')
        self.query('''INSERT INTO learner_progress_entries
            (learner_id,component_ref,kind,accepted,actual_seconds)
            VALUES (1,'c1','activity_event',true,7200)''')
        rows = status.load_records([1], ['c1'])
        self.assertEqual(len(rows), 1)
        self.assertEqual(status.component_reference(rows[0]), 'c1')
        self.assertEqual(status.facts(rows)['acceptedOtjh'], 0.5)

    def test_staff_edit_with_blank_corrected_reference_updates_the_scoped_existing_record(self):
        self.query('''INSERT INTO learner_progress_entries
            (learner_id,enrolment_id,component_ref,curriculum_component_ref,kind,accepted,actual_seconds,feedback)
            VALUES (1,91,' c1 ','','component',true,1800,'Original feedback')''')
        self.save(self.payload())
        rows = self.query('SELECT * FROM learner_progress_entries')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['actual_seconds'], 3617)
        self.assertEqual(rows[0]['feedback'], 'Original feedback')
        self.assertEqual(rows[0]['component_ref'], ' c1 ')

    def test_staff_declared_hours_carry_the_verified_component_key(self):
        self.save(self.payload())
        row = self.query('SELECT * FROM learner_progress_entries')[0]
        self.assertEqual((row['component_ref'], row['curriculum_component_fk']), ('c1', 'c1'))
        self.assertIsNone(row['curriculum_component_ref'])

    def test_staff_edit_sets_the_key_without_rewriting_the_original_references(self):
        self.query('''INSERT INTO learner_progress_entries
            (learner_id,enrolment_id,component_ref,curriculum_component_ref,kind,accepted,actual_seconds)
            VALUES (1,91,' c1 ','','component',true,1800)''')
        self.save(self.payload())
        rows = self.query('SELECT * FROM learner_progress_entries')
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['component_ref'], rows[0]['curriculum_component_ref']), (' c1 ', ''))
        self.assertEqual(rows[0]['curriculum_component_fk'], 'c1')

    def test_enrichment_counts_module_ref_rows_once_and_reports_completion(self):
        payload = {'identifier':'MOD-1', 'otjhAchievement':{'learners':[{'learnerId':1,'plannedOtjh':10}]},
            'learnerActivityPlan':[{'learnerId':1,'componentId':'c0','componentType':'reading','calculatedStatus':'completed'},
                                   {'learnerId':1,'componentId':'c1','componentType':'reading'}]}
        rows = [{'id':1,'learner_id':1,'component_ref':'c0','module_ref':'MOD-1','actual_seconds':3600,'accepted':True,'canonical_activity_key':'k0'},
                # Same canonical activity under a component the module no longer has: not counted twice.
                {'id':2,'learner_id':1,'component_ref':'old-c0','module_ref':'MOD-1','actual_seconds':3600,'accepted':True,'canonical_activity_key':'k0'},
                {'id':3,'learner_id':1,'component_ref':'old-c9','module_ref':'MOD-1','actual_seconds':1800,'accepted':True,'canonical_activity_key':'k9'}]
        def bulk(sql, params=()):
            if sql.lstrip().startswith('WITH selected AS'): return rows
            if "SELECT 'protected' AS row_kind" in sql: return []
            if sql.lstrip().startswith('SELECT * FROM "learner_progress_entries"'):
                self.assertIn('module_ref=%s', sql)
                self.assertEqual(params[-1], 'MOD-1')
                return rows
            if 'learners' in sql: return [{'id':1,'coach_email':''}]
            if 'modules' in sql: return [{'tutor_email':''}]
            return []
        with patch.object(status,'query',side_effect=bulk) as read, patch.object(status,'_accesses_of',return_value={'curriculum'}):
            status.enrich(payload,self.actor)
        # Canonical hour reads add component, source, segment and attendance
        # batches; each remains a single call for all scoped records.
        self.assertEqual(read.call_count,8)
        self.assertEqual(sum('WITH selected AS' in call.args[0] for call in read.call_args_list),1)
        self.assertEqual(sum('learner_activity_reporting_segments' in call.args[0] for call in read.call_args_list),1)
        progress = payload['activityLogProgress']['learners'][0]
        self.assertEqual((progress['completedActivities'], progress['totalActivities']), (1, 2))
        self.assertEqual((progress['earlierRecords'], progress['earlierOtjh']), (1, 0.5))
        self.assertEqual(payload['activityLogOtjh']['achievedTotal'],1)
        self.assertEqual(payload['activityLogOtjh']['historicalTotal'],0.5)

    def test_endpoint_denies_unauthenticated_and_unauthorized_roles_and_preserves_csrf(self):
        factory = RequestFactory()
        for role, grants, expected in [('learner',{'curriculum'},403),('employer',{'curriculum'},403),('staff',set(),403),('staff',{'coach'},200)]:
            account = SimpleNamespace(id=7,email='coach@example.com',role=role)
            with patch('login.permissions.authenticate_request',return_value=account), patch('login.permissions._accesses_of',return_value=grants):
                request=factory.get('/status/')
                request.login_account=account
                response=status.activity_status(request,'MOD-1',1,'c1')
                self.assertEqual(response.status_code,expected)
        with patch('login.permissions.authenticate_request',return_value=None):
            self.assertEqual(status.activity_status(factory.get('/status/'),'MOD-1',1,'c1').status_code,401)
        from django.middleware.csrf import CsrfViewMiddleware
        rejection=CsrfViewMiddleware(lambda request: None).process_view(factory.post('/status/',data={}),status.activity_status,(),{})
        self.assertEqual(rejection.status_code,403)
        self.assertFalse(getattr(status.activity_status,'csrf_exempt',False))

    def test_history_read_is_scoped_and_does_not_expose_recovery_snapshots(self):
        self.save(self.payload())
        self.actor.role='staff'
        with patch('login.permissions.authenticate_request',return_value=self.actor), patch('login.permissions._accesses_of',return_value={'curriculum'}):
            request=RequestFactory().get('/status/'); request.login_account=self.actor
            response=status.activity_status(request,'MOD-1',1,'c1')
        history=json.loads(response.content)['history']
        self.assertEqual(history[0]['displayStatus'],'completed')
        self.assertEqual(history[0]['actor_id'],7)
        self.assertNotIn('after_snapshot',history[0])
        self.assertNotIn('before_snapshot',history[0])

    def attendance_payload(self, mode='attended', date='2026-10-01'):
        self.component.update(type='live_session', settings_json={'teamsOccurrenceId': 'occ-1'})
        self.db.execute("INSERT INTO live_sessions SELECT 'series-1','MOD-1','scheduled' WHERE NOT EXISTS (SELECT 1 FROM live_sessions)")
        self.db.execute("INSERT INTO live_session_occurrences SELECT 'occ-1','series-1','2026-10-01T08:00:00Z','2026-10-01T10:30:00Z','scheduled' WHERE NOT EXISTS (SELECT 1 FROM live_session_occurrences)")
        self.db.commit()
        payload = self.payload()
        payload.pop('startedAt')
        return {**payload, 'attendanceMode': mode, 'timeEntryMode': 'input', 'activityDate': date}

    def test_attended_credits_fixed_150_minutes_once_and_preserves_raw_teams_and_other_learner(self):
        payload = self.attendance_payload()
        self.db.execute("INSERT INTO live_session_learner_attendance VALUES ('occ-1',1,'absent')")
        self.db.execute("INSERT INTO learner_progress_entries (learner_id,component_ref,actual_seconds,accepted) VALUES (2,'c1',600,true)")
        self.db.commit()
        result = self.save({**payload, 'durationSeconds': 1})
        self.assertEqual((result['actualOtjh'], result['acceptedOtjh'], result['attendanceMode']), (2.5, 2.5, 'attended'))
        rows = self.query('SELECT * FROM learner_progress_entries WHERE learner_id=1')
        self.assertEqual(len(rows), 2)
        allocation = next(row for row in rows if row['kind'] == 'staff_hours')
        confirmation = next(row for row in rows if row['kind'] == 'activity_event')
        self.assertEqual(allocation['reporting_timestamp_label'], 'attended')
        self.assertEqual(status.input_activity_date(allocation), '2026-10-01')
        self.assertIsNone(result['startedAt']); self.assertIsNone(result['endedAt'])
        self.assertFalse(confirmation['accepted']); self.assertIsNone(confirmation['actual_seconds'])
        self.assertEqual(confirmation['claimed_seconds'], 9000)
        self.assertEqual(confirmation['time_tracking_session_ref'], 'teams:occ-1-2026-10-01')
        self.save(self.attendance_payload())
        self.assertEqual(len(self.query('SELECT * FROM learner_progress_entries WHERE learner_id=1')), 2)
        self.save(self.payload('not_started'))
        self.assertEqual(status.facts(status.load_records([1], ['c1']))['acceptedOtjh'], 2.5)
        self.assertEqual(self.query('SELECT * FROM live_session_learner_attendance')[0]['attendance_status'], 'absent')
        self.assertEqual(self.query('SELECT * FROM learner_progress_entries WHERE learner_id=2')[0]['actual_seconds'], 600)
        audit = self.query('SELECT * FROM learner_activity_display_audit ORDER BY id')[0]
        self.assertEqual(json.loads(audit['after_snapshot'])['attendanceConfirmations'][0]['claimed_seconds'], 9000)
        self.assertEqual(audit['actor_id'], 7)

    def test_recording_input_and_timestamp_use_declared_hours_without_asserting_presence(self):
        for mode in ('input', 'timestamp'):
            with self.subTest(mode=mode):
                payload = self.attendance_payload('recording')
                if mode == 'timestamp':
                    payload.pop('activityDate')
                    payload.update(timeEntryMode='timestamp', startedAt='2026-10-01T13:04:13+01:00')
                result = self.save(payload)
                self.assertEqual(result['actualOtjh'], 3617 / 3600)
                self.assertEqual(result['attendanceMode'], 'recording')
                self.assertEqual(result['timeEntryMode'], mode)
                self.assertEqual(self.query("SELECT * FROM learner_progress_entries WHERE feed_kind='attendance_confirmation'"), [])
        self.assertIsNotNone(result['endedAt'])

    def test_recording_rejects_double_credit_even_after_not_started_and_raw_attendance_is_present(self):
        self.save(self.attendance_payload())
        self.save(self.payload('not_started'))
        with self.assertRaises(ServiceError) as error: self.save(self.attendance_payload('recording'))
        self.assertEqual(error.exception.code, 'already_attended')
        self.db.execute('DELETE FROM learner_progress_entries'); self.db.commit()
        self.db.execute("INSERT INTO live_session_learner_attendance VALUES ('occ-1',1,'present')"); self.db.commit()
        with self.assertRaises(ServiceError) as error: self.save(self.attendance_payload('recording'))
        self.assertEqual(error.exception.code, 'already_attended')

    def test_attendance_requires_correct_occurrence_date_and_no_earlier_recording(self):
        with self.assertRaises(ServiceError): self.save(self.attendance_payload(date='2026-09-30'))
        with self.assertRaises(ServiceError): self.save(self.attendance_payload('recording', date='2026-09-30'))
        payload = self.attendance_payload()
        self.component['settings_json']['teamsOccurrenceId'] = 'other-module-occurrence'
        with self.assertRaises(ServiceError) as error: self.save(payload)
        self.assertEqual(error.exception.code, 'source_review_required')
        self.assertEqual(self.query('SELECT * FROM learner_progress_entries'), [])

    def test_attendance_audit_failure_rolls_back_confirmation_and_hours(self):
        payload = self.attendance_payload()
        read = status.query
        def fail(sql, params=()):
            if 'INSERT INTO "learner_activity_display_audit"' in sql: raise DatabaseError('Audit unavailable')
            return read(sql, params)
        with patch.object(status, 'query', side_effect=fail), self.assertRaises(DatabaseError): self.save(payload)
        self.assertEqual(self.query('SELECT * FROM learner_progress_entries'), [])
        self.assertEqual(self.query('SELECT * FROM learner_activity_display_overrides'), [])

    def test_previously_absent_allocation_is_credited_without_changing_result_evidence(self):
        payload = self.attendance_payload()
        self.db.execute("INSERT INTO learner_progress_entries (learner_id,entry_order,component_ref,kind,actual_seconds,accepted,feedback,reporting_month) VALUES (1,1,'c1','component',0,false,'Original evidence','2026-10')"); self.db.commit()
        result = self.save(self.attendance_payload())
        self.assertEqual(result['acceptedOtjh'], 2.5)
        allocation = status.load_records([1], ['c1'])[0]
        self.assertEqual(allocation['feedback'], 'Original evidence')

    def test_unlinked_lecture_uses_explicit_date_and_duplicate_occurrence_allocations_are_refused(self):
        payload = self.attendance_payload()
        self.component['settings_json'] = {}
        self.save(payload)
        event = self.query("SELECT * FROM learner_progress_entries WHERE feed_kind='attendance_confirmation'")[0]
        self.assertEqual(event['time_tracking_session_ref'], 'component:c1:2026-10-01')
        with self.assertRaises(ServiceError):
            self.save({**self.payload(), 'attendanceMode': 'attended', 'timeEntryMode': 'input', 'activityDate': '2026-10-02'})
        self.db.execute('DELETE FROM learner_progress_entries'); self.db.commit()
        payload = self.attendance_payload()
        source = status.encode({'original_source_ref': 'attendance:occ-1'})
        self.query('INSERT INTO learner_progress_entries (learner_id,component_ref,actual_seconds,accepted,source_payload) VALUES (1,\'c2\',9000,true,%s)', [source]); self.db.commit()
        with self.assertRaises(ServiceError) as error: self.save(payload)
        self.assertEqual(error.exception.code, 'duplicate_attendance')

    def test_attendance_locked_month_is_rejected_before_confirmation_or_override(self):
        payload = self.attendance_payload()
        self.db.execute("INSERT INTO learner_monthly_targets (learner_id,report_month,month_status) VALUES (1,'2026-10','locked')"); self.db.commit()
        with self.assertRaises(ServiceError) as error: self.save(payload)
        self.assertEqual(error.exception.code, 'month_locked')
        self.assertEqual(self.query('SELECT * FROM learner_progress_entries'), [])
        self.assertEqual(self.query('SELECT * FROM learner_activity_display_overrides'), [])

    def test_attendance_enrichment_is_batched_and_respects_actor_ownership(self):
        payload = {'identifier': 'MOD-1', 'learnerActivityPlan': [
            {'learnerId': 1, 'componentId': f'c{i}', 'componentType': 'live_session'} for i in range(100)]}
        def bulk(sql, params=()):
            if sql.lstrip().startswith('WITH selected AS'): return []
            if "SELECT 'protected' AS row_kind" in sql: return []
            if 'learner_monthly_signatures' in sql or 'learner_monthly_targets' in sql: return []
            if 'components' in sql: return [{'id': f'c{i}', 'type': 'live_session', 'settings_json': {'sessionDate': '2026-10-01'}} for i in range(100)]
            if 'learners' in sql: return [{'id': 1, 'coach_email': 'another@example.com'}]
            return []
        with patch.object(status, 'query', side_effect=bulk) as read, patch.object(status, '_accesses_of', return_value={'coach'}):
            status.enrich(payload, self.actor)
        self.assertEqual(read.call_count, 11)  # Includes canonical hour and attendance batches.
        single = {**payload, 'learnerActivityPlan':[dict(payload['learnerActivityPlan'][0])]}
        with patch.object(status,'query',side_effect=bulk) as single_read, patch.object(status,'_accesses_of',return_value={'coach'}):
            status.enrich(single,self.actor)
        self.assertEqual(single_read.call_count,read.call_count)
        self.assertTrue(all(not row['canChangeStatus'] for row in payload['learnerActivityPlan']))
        self.assertTrue(all(row['lectureDate'] == '2026-10-01' for row in payload['learnerActivityPlan']))

    def test_active_lecture_cannot_be_confirmed_as_attended_or_recording(self):
        class DuringLecture(datetime):
            @classmethod
            def now(cls, zone=None):
                return datetime(2026, 10, 1, 9, tzinfo=timezone.utc).astimezone(zone or timezone.utc)
        for mode in ('attended', 'recording'):
            payload = self.attendance_payload(mode)
            with patch.object(status, 'datetime', DuringLecture), self.assertRaises(ServiceError) as error:
                self.save(payload)
            self.assertIn('after the lecture has ended', str(error.exception))
        self.assertEqual(self.query('SELECT * FROM learner_progress_entries'), [])

    def test_series_link_needs_unique_occurrence_and_existing_confirmation_metadata_is_retained(self):
        payload = self.attendance_payload()
        self.component['settings_json'] = {'teamsLiveSessionId': 'series-1'}
        details = status.encode({'startsAt': '2026-10-01T08:00:00Z', 'ksbs': ['K1'], 'originalEvidence': 'Retain'})
        self.query('''INSERT INTO learner_progress_entries (learner_id,entry_order,kind,feed_kind,time_tracking_session_ref,
            claimed_seconds,time_tracking_calculation,submitted_at) VALUES (1,1,'activity_event','attendance_confirmation',
            'teams:occ-1-2026-10-01',7200,%s,'2026-10-01T11:00:00Z')''', [details]); self.db.commit()
        self.save(payload)
        event = self.query("SELECT * FROM learner_progress_entries WHERE feed_kind='attendance_confirmation'")[0]
        self.assertEqual(json.loads(event['time_tracking_calculation'])['originalEvidence'], 'Retain')
        self.assertEqual(json.loads(event['time_tracking_calculation'])['ksbs'], ['K1'])
        self.assertEqual(event['claimed_seconds'], 9000)
        self.db.execute("INSERT INTO live_session_occurrences VALUES ('occ-2','series-1','2026-10-02T08:00:00Z','2026-10-02T10:30:00Z','scheduled')"); self.db.commit()
        with self.assertRaises(ServiceError) as error: self.save({**self.payload(), 'attendanceMode': 'attended', 'timeEntryMode': 'input', 'activityDate': '2026-10-01'})
        self.assertEqual(error.exception.code, 'source_review_required')


class ActivityScopeTests(SimpleTestCase):
    def run_resolution(self, assigned=1, actor_exists=True, component=True, coach='coach@example.com'):
        actor=SimpleNamespace(id=7,email='coach@example.com')
        owner={'id':1,'enrolment_id':91,'coach_email':coach}
        def read(sql, params=()):
            if 'learners' in sql: return [owner]
            if 'modules' in sql: return [{'module_catalogue_id':'MOD-1'}]
            if 'components' in sql: return [{'id':'c1','module_catalogue_id':'MOD-1'}] if component else []
            if 'Login_accounts' in sql: return [{'id':7}] if actor_exists else []
            return []
        with composition_patch('curriculum_api.views.assigned_learners_for_scope',return_value=[{'id':assigned}]), \
             patch.object(status,'query',side_effect=read), \
             patch.object(status.curriculum_names,'attach',side_effect=lambda kind,rows: rows), \
             patch.object(status,'_accesses_of',return_value={'coach'}), \
             patch('learner_api.canonical_learning.require_profile',side_effect=AssertionError('Do not resolve by enrolment')):
            return status.resolve(actor,'MOD-1',1,'c1')

    def test_owned_assigned_canonical_learner_is_allowed_without_enrolment_resolution(self):
        self.assertEqual(self.run_resolution()[0]['enrolment_id'],91)

    def test_other_learner_component_actor_and_owner_are_refused(self):
        for options,code in [({'assigned':2},'not_found'),({'actor_exists':False},'actor_not_found'),({'component':False},'not_found'),({'coach':'other@example.com'},'forbidden')]:
            with self.assertRaises(ServiceError) as error: self.run_resolution(**options)
            self.assertEqual(error.exception.code,code)
