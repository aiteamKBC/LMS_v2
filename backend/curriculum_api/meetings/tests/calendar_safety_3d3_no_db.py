"""Actual source safety checks with synthetic storage, clock and Graph only."""
import copy
import json
import types
from datetime import datetime, timezone
from unittest.mock import Mock, patch

from .test_calendar_actions_no_db import ManagementTests, Frozen, CalendarStateError, ActionNotSent
from .test_teams_imported_meeting_edit_no_db import OriginalMeetingEditTests
from .test_calendar_state_no_db import functions, ROOT
from .test_teams_imported_calendar_update_no_db import load_functions, ImportedCalendarUpdateTests


class Clock(Frozen):
    instant = datetime(2026, 9, 16, 12, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):
        return cls.instant.astimezone(tz) if tz else cls.instant.replace(tzinfo=None)


class ManagedSafetyTests(ManagementTests):
    def setUp(self):
        super().setUp()
        Clock.instant = datetime(2026, 9, 16, 12, tzinfo=timezone.utc)
        self.ns['datetime'] = Clock

    def test_calendar_decision_change_invalidates_actual_review(self):
        reviewed = self.move()
        self.calendar_material['decisions'] = [('H', 'exclude')]
        with self.assertRaisesRegex(CalendarStateError, 'changed after review'):
            self.confirm(reviewed)
        self.ns['graph_action'].assert_not_called()

    def test_source_clock_crossing_before_confirm_does_not_send(self):
        reviewed = self.move()
        Clock.instant = self.ns['utc_datetime'](self.rows[0]['scheduled_start'])
        result = self.confirm(reviewed)
        self.assertEqual(result['status'], 'failed')
        self.ns['graph_action'].assert_not_called()
        self.ns['persist_move'].assert_not_called()

    def test_clock_crossing_during_transport_preflight_prevents_mutation(self):
        reviewed = self.move()
        writes = []
        def transport(series, command, comment, notify=True, *, before_send):
            Clock.instant = self.ns['utc_datetime'](self.rows[0]['scheduled_start'])
            before_send()
            writes.append(command)
            return True
        self.ns['graph_action'].side_effect = transport
        self.assertEqual(self.confirm(reviewed)['status'], 'failed')
        self.assertEqual(writes, [])
        self.ns['persist_move'].assert_not_called()

    def test_eligibility_change_during_transport_preflight_prevents_mutation(self):
        reviewed = self.move()
        def transport(series, command, comment, notify=True, *, before_send):
            self.rows[0]['attendance_report_id'] = 'SYNTHETIC-HISTORY'
            before_send()
            self.fail('Mutation must not be reached')
        self.ns['graph_action'].side_effect = transport
        self.assertEqual(self.confirm(reviewed)['status'], 'failed')
        self.ns['persist_move'].assert_not_called()

    def test_completed_first_move_preserved_when_second_calendar_check_fails(self):
        reviewed = self.review('reschedule', scope='series', changes=[
            dict(sessionNumber=1, startDateTimeUtc='2026-10-09T11:00:00Z', durationMinutes=120),
            dict(sessionNumber=2, startDateTimeUtc='2026-10-16T11:00:00Z', durationMinutes=120)])
        sent = []
        def transport(series, command, comment, notify=True, *, before_send):
            if sent:
                self.calendar_material['decisions'] = [('H', 'exclude')]
            before_send()
            sent.append(command['occurrenceId'])
            return True
        self.ns['graph_action'].side_effect = transport
        result = self.confirm(reviewed)
        self.assertEqual((result['status'], result['completed']), ('failed', 1))
        self.assertEqual(len(sent), 1)
        self.assertEqual(self.ns['persist_move'].call_count, 1)
        self.ns['continue_action']('LIVE-1', self.saved['management']['id'], send=False)
        self.assertEqual(len(sent), 1)

    def test_historical_occurrence_cancel_keeps_existing_policy(self):
        command = {'action': 'cancel', 'occurrenceId': self.rows[0]['id'], 'sessionNumber': self.rows[0]['session_number']}
        Clock.instant = datetime(2040, 1, 1, tzinfo=timezone.utc)
        self.ns['validate_unsent_move'](self.series, self.rows, command)

    def test_identity_mismatch_and_attendance_are_rejected(self):
        command = {'action': 'reschedule', 'occurrenceId': self.rows[0]['id'], 'sessionNumber': 999,
                   'start': '2040-01-01T10:00:00Z'}
        with self.assertRaises(ActionNotSent):
            self.ns['validate_unsent_move'](self.series, self.rows, command)
        command['sessionNumber'] = self.rows[0]['session_number']
        for key in ('actual_start', 'attendance_report_id', 'participant_count'):
            rows = copy.deepcopy(self.rows)
            rows[0][key] = 1
            with self.subTest(key=key), self.assertRaises(ActionNotSent):
                self.ns['validate_unsent_move'](self.series, rows, command)

    def test_destination_clock_crossing_is_rejected(self):
        command = {'action': 'reschedule', 'occurrenceId': self.rows[0]['id'], 'sessionNumber': self.rows[0]['session_number'],
                   'start': Clock.instant.isoformat()}
        with self.assertRaises(ActionNotSent):
            self.ns['validate_unsent_move'](self.series, self.rows, command)

    def test_managed_calendar_unavailable_maps_to_503(self):
        from django.http import JsonResponse
        from curriculum_api.delivery_calendar import CalendarUnavailable
        ns = dict(self.ns, JsonResponse=JsonResponse)
        ns['signing'] = types.SimpleNamespace(BadSignature=type('BadSignature', (Exception,), {}))
        load_functions(ROOT / 'teams_calendar_actions.py', ns, {'calendar_action'})
        ns['action_preview'] = Mock(side_effect=CalendarUnavailable('Synthetic unavailable calendar'))
        response = ns['calendar_action'](types.SimpleNamespace(body=b'{"stage":"review"}', login_account=types.SimpleNamespace(pk=1)), 'LIVE-1')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(json.loads(response.content), {'error': 'Synthetic unavailable calendar'})

    def test_unavailable_during_send_preserves_attempt_ledger_and_propagates(self):
        from curriculum_api.delivery_calendar import CalendarUnavailable
        reviewed = self.move()
        def transport(series, command, comment, notify=True, *, before_send):
            raise CalendarUnavailable('Synthetic read failure before mutation')
        self.ns['graph_action'].side_effect = transport
        with self.assertRaises(CalendarUnavailable):
            self.confirm(reviewed)
        self.assertEqual(self.saved['management']['status'], 'uncertain')
        self.assertEqual(self.saved['management']['commands'][0]['state'], 'attempted')
        self.ns['persist_move'].assert_not_called()

    def test_unavailable_does_not_downgrade_concurrent_managed_completion(self):
        from curriculum_api.delivery_calendar import CalendarUnavailable
        reviewed = self.move()
        def transport(series, command, comment, notify=True, *, before_send):
            self.saved['management']['status'] = 'done'
            self.saved['management']['commands'][0]['state'] = 'done'
            raise CalendarUnavailable('Completion raced with unavailable read')
        self.ns['graph_action'].side_effect = transport
        with self.assertRaises(CalendarUnavailable):
            self.confirm(reviewed)
        self.assertEqual(self.saved['management']['status'], 'done')
        self.assertEqual(self.saved['management']['commands'][0]['state'], 'done')


class ImportedSafetyTests(OriginalMeetingEditTests):
    def prepare_move(self, *, people=False):
        self.objects['users/OWNER/events/O-1'] = {**copy.deepcopy(self.events[0]), '@odata.etag': 'INSTANCE-1'}
        self.calendar.instances.side_effect = lambda *_: [copy.deepcopy(self.objects['users/OWNER/events/O-1'])]
        changes = {'sessions': [{'sessionNumber': 1, 'start': '2030-10-18T12:00:00Z', 'durationMinutes': 120}]}
        if people:
            changes['language'] = 'ar-EG'
        return self.prepare_edit(changes)

    def test_actual_imported_fingerprint_changes_with_calendar_only(self):
        with patch('curriculum_api.delivery_calendar.calendar_review_material', return_value={'decisions': []}) as material:
            first = self.original_load_edit('LIVE')[-1]
            material.return_value = {'decisions': [('H', 'exclude')]}
            self.assertNotEqual(self.original_load_edit('LIVE')[-1], first)

    def test_imported_clock_crossing_after_graph_read_blocks_move(self):
        reviewed = self.prepare_move()
        read = self.client.read.side_effect
        def crossing(path, **kwargs):
            result = read(path, **kwargs)
            if path.endswith('/O-1'):
                Clock.instant = datetime(2030, 10, 18, 11, tzinfo=timezone.utc)
                self.ns['datetime'] = Clock
            return result
        self.client.read.side_effect = crossing
        result = self.ns['confirm_edit']('LIVE', {'previewToken': reviewed['previewToken'], 'acknowledge': True}, 'STAFF', self.access)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(self.writes, [])
        self.ns['persist_move'].assert_not_called()

    def test_imported_eligibility_rechecked_after_graph_read(self):
        reviewed = self.prepare_move()
        read = self.client.read.side_effect
        def attendance(path, **kwargs):
            result = read(path, **kwargs)
            if path.endswith('/O-1'):
                self.rows[0]['attendance_report_id'] = 'NEW-HISTORY'
            return result
        self.client.read.side_effect = attendance
        self.assertEqual(self.ns['confirm_edit']('LIVE', {'previewToken': reviewed['previewToken'], 'acknowledge': True}, 'STAFF', self.access)['status'], 'blocked')
        self.assertEqual(self.writes, [])

    def test_clock_crossing_during_attempt_commit_prevents_patch(self):
        reviewed = self.prepare_move()
        save = self.ns['save_operation']
        def delayed_save(*args):
            save(*args)
            Clock.instant = datetime(2030, 10, 18, 11, tzinfo=timezone.utc)
            self.ns['datetime'] = Clock
        self.ns['save_operation'] = delayed_save
        result = self.ns['confirm_edit']('LIVE', {'previewToken': reviewed['previewToken'], 'acknowledge': True}, 'STAFF', self.access)
        self.assertEqual(result['status'], 'verification_pending')
        self.assertEqual(self.writes, [])
        self.ns['persist_move'].assert_not_called()

    def test_unavailable_before_pending_imported_write_propagates(self):
        from curriculum_api.delivery_calendar import CalendarUnavailable
        reviewed = self.prepare_move()
        original = self.ns['load_edit'].side_effect
        calls = 0
        def loading(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise CalendarUnavailable('Synthetic calendar failure')
            return original(*args, **kwargs)
        self.ns['load_edit'].side_effect = loading
        with self.assertRaises(CalendarUnavailable):
            self.ns['confirm_edit']('LIVE', {'previewToken': reviewed['previewToken'], 'acknowledge': True}, 'STAFF', self.access)
        self.assertEqual(self.writes, [])
        self.assertEqual(self.snapshot[self.calendar.KEY]['status'], 'failed')

    def test_unavailable_preserves_concurrent_imported_attempt_and_completion(self):
        from curriculum_api.delivery_calendar import CalendarUnavailable
        for terminal in (False, True):
            with self.subTest(terminal=terminal):
                self.snapshot = {}
                reviewed = self.prepare_move()
                original = self.ns['load_edit'].side_effect
                calls = 0
                def racing_read(*args, **kwargs):
                    nonlocal calls
                    calls += 1
                    if calls == 3:
                        latest = self.snapshot[self.calendar.KEY]
                        latest['commands'][0]['attempted'] = True
                        if terminal:
                            latest['commands'][0]['done'] = True
                            latest['status'] = 'done'
                        raise CalendarUnavailable('Concurrent attempt then unavailable read')
                    return original(*args, **kwargs)
                self.ns['load_edit'].side_effect = racing_read
                with self.assertRaises(CalendarUnavailable):
                    self.ns['confirm_edit']('LIVE', {'previewToken': reviewed['previewToken'], 'acknowledge': True}, 'STAFF', self.access)
                latest = self.snapshot[self.calendar.KEY]
                self.assertTrue(latest['commands'][0]['attempted'])
                self.assertEqual(latest['status'], 'done' if terminal else 'uncertain')
                if terminal:
                    self.assertTrue(latest['commands'][0]['done'])
                self.assertEqual(self.writes, [])
                self.ns['load_edit'].side_effect = original

    def test_partial_imported_save_preserves_confirmed_command_without_resend(self):
        reviewed = self.prepare_move(people=True)
        read = self.client.read.side_effect
        def crossing(path, **kwargs):
            result = read(path, **kwargs)
            if path.endswith('/O-1') and self.writes:
                Clock.instant = datetime(2030, 10, 18, 11, tzinfo=timezone.utc)
                self.ns['datetime'] = Clock
            return result
        self.client.read.side_effect = crossing
        result = self.ns['confirm_edit']('LIVE', {'previewToken': reviewed['previewToken'], 'acknowledge': True}, 'STAFF', self.access)
        self.assertEqual(result['status'], 'verification_pending')
        self.assertEqual(len(self.writes), 1)
        commands = self.snapshot[self.calendar.KEY]['commands']
        self.assertTrue(commands[0]['done'])
        self.assertFalse(commands[1]['attempted'])
        self.ns['execute_edit']('LIVE', self.snapshot[self.calendar.KEY]['id'], 'STAFF', self.access, send=False)
        self.assertEqual(len(self.writes), 1)

    def test_imported_calendar_unavailable_maps_to_503(self):
        from django.http import JsonResponse
        from curriculum_api.delivery_calendar import CalendarUnavailable
        ns = self.calendar.__dict__
        ns['JsonResponse'] = JsonResponse
        ns['signing'] = types.SimpleNamespace(BadSignature=type('BadSignature', (Exception,), {}))
        ns['CalendarConnectionError'] = type('ConnectionError', (Exception,), {})
        ns['access_for'] = Mock(side_effect=CalendarUnavailable('Synthetic unavailable calendar'))
        load_functions(ROOT / 'teams_imported_calendar_update.py', ns, {'imported_calendar_update'})
        ns['__package__'] = 'curriculum_api'
        response = ns['imported_calendar_update'](types.SimpleNamespace(body=b'{}', login_account=types.SimpleNamespace(pk=1)), 'LIVE', 'preview')
        self.assertEqual(response.status_code, 503)


class ExtensionReviewTests(ImportedCalendarUpdateTests):
    def test_extension_fingerprint_includes_calendar_with_unchanged_targets(self):
        self.assert_separate_meeting_keeps_its_slot({'teamsMeetingScope': 'extra'})
        actual = self.ns['load_local']
        versions = []
        def capture(*args, **kwargs):
            result = actual(*args, **kwargs)
            versions.append(result[5])
            return result
        self.ns['load_local'] = capture
        self.assert_separate_meeting_keeps_its_slot({'teamsMeetingScope': 'extra'})
        self.calendar_material['decisions'] = [('H', 'exclude')]
        self.assert_separate_meeting_keeps_its_slot({'teamsMeetingScope': 'extra'})
        self.assertNotEqual(versions[0], versions[1])

    def test_unavailable_preserves_concurrent_extension_attempt_and_completion(self):
        from curriculum_api.delivery_calendar import CalendarUnavailable
        for terminal in (False, True):
            with self.subTest(terminal=terminal):
                self.ledger(self.operation())
                client = Mock()
                client.__enter__ = Mock(return_value=client)
                client.__exit__ = Mock(return_value=False)
                client.read.return_value = copy.deepcopy(self.master)
                self.ns['CalendarClient'] = Mock(return_value=client)
                def racing_read(*args, **kwargs):
                    latest = self.snapshot[self.ns['KEY']]
                    latest['attempted'] = True
                    if terminal:
                        latest['status'] = 'done'
                    raise CalendarUnavailable('Concurrent extension then unavailable read')
                self.ns['load_local'].side_effect = racing_read
                with self.assertRaises(CalendarUnavailable):
                    self.ns['execute']('LIVE', 'OP', 'LMS-ACTOR', self.access, send=True)
                latest = self.snapshot[self.ns['KEY']]
                self.assertTrue(latest['attempted'])
                self.assertEqual(latest['status'], 'done' if terminal else 'uncertain')
                client.extend.assert_not_called()
