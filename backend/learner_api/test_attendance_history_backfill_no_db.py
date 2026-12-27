"""Verified-history safety cases. These tests never connect to a database."""
from copy import deepcopy
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from django.core.management.base import CommandError

from learner_api.management.commands import backfill_attendance_mode_history as repair
from learner_api.live_attendance_reporting import project_live_attendance
from learner_api.attendance_rules import attendance_outcome


class VerifiedHistoryTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)
        self.at = self.now - timedelta(days=10)
        self.updated = self.now - timedelta(days=1)
        self.payload = {'version': 1, 'target_fingerprint': 'target', 'learners': [{
            'learner_id': 123, 'expected_mode': 'lazy', 'expected_updated_at': self.updated.isoformat(),
            'events': [{'previous_mode': 'live', 'mode': 'lazy', 'effective_at': self.at.isoformat(),
                        'inferred': False, 'evidence': 'Synthetic approval record APPROVAL-123'}],
        }]}
        self.preferences = {123: ('lazy', self.updated), 456: ('live', self.updated)}

    def parse(self, payload=None):
        return repair.parse_manifest(json.dumps(payload or self.payload), now=self.now)[1]

    def test_verified_transition_keeps_live_obligations_before_approval(self):
        entries = self.parse()
        inserts = repair.plan_backfill(entries, self.preferences, {})
        self.assertEqual(inserts, [(123, 'live', 'lazy', self.at, False)])
        timeline = ('live', [(event[3], event[2]) for event in inserts])
        rows = [{'session_date': day.date(), 'scheduled_end': day, 'attendance_status': 'absent'}
                for day in (self.at - timedelta(days=1), self.at + timedelta(days=1))]
        self.assertEqual([attendance_outcome(row, self.now)[1] for row in
                          project_live_attendance(rows, timeline, now=self.now)], [True, False])

    def test_updated_at_is_not_used_as_a_conversion_date(self):
        self.payload['learners'][0]['events'] = []
        with self.assertRaisesRegex(CommandError, 'Verified events'):
            self.parse()

    def test_all_missing_recorded_learners_must_be_covered(self):
        preferences = {**self.preferences, 789: ('lazy', self.updated)}
        with self.assertRaisesRegex(CommandError, '1 Recorded'):
            repair.plan_backfill(self.parse(), preferences, {})

    def test_request_timestamp_drift_prevents_write_even_if_mode_is_unchanged(self):
        preferences = {123: ('lazy', self.updated + timedelta(seconds=1))}
        with self.assertRaisesRegex(CommandError, 'preference changed'):
            repair.plan_backfill(self.parse(), preferences, {})

    def test_current_mode_drift_is_rejected(self):
        with self.assertRaisesRegex(CommandError, 'preference changed'):
            repair.plan_backfill(self.parse(), {123: ('live', self.updated)}, {})

    def test_unknown_learner_is_rejected(self):
        with self.assertRaisesRegex(CommandError, 'missing'):
            repair.plan_backfill(self.parse(), {}, {})

    def test_exact_rerun_adds_no_duplicate_events(self):
        entries = self.parse()
        self.assertEqual(repair.plan_backfill(entries, self.preferences, {123: entries[123][2]}), [])

    def test_existing_different_history_is_preserved(self):
        existing = {123: [('lazy', 'lazy', self.at, False)]}
        original = deepcopy(existing)
        with self.assertRaisesRegex(CommandError, 'never overwrites'):
            repair.plan_backfill(self.parse(), self.preferences, existing)
        self.assertEqual(existing, original)

    def test_inferred_events_are_rejected(self):
        for inferred in (True, None, 0, 'false'):
            with self.subTest(inferred=inferred):
                self.payload['learners'][0]['events'][0]['inferred'] = inferred
                with self.assertRaisesRegex(CommandError, 'inferred=false'):
                    self.parse()

    def test_each_date_requires_evidence(self):
        self.payload['learners'][0]['events'][0]['evidence'] = ' '
        with self.assertRaisesRegex(CommandError, 'source evidence'):
            self.parse()

    def test_naive_dates_are_rejected_for_events_and_snapshots(self):
        for event_date in (True, False):
            payload = deepcopy(self.payload)
            if event_date:
                payload['learners'][0]['events'][0]['effective_at'] = '2026-11-01T12:00:00'
            else:
                payload['learners'][0]['expected_updated_at'] = '2026-11-01T12:00:00'
            with self.assertRaisesRegex(CommandError, 'Naive'):
                self.parse(payload)

    def test_offsets_are_normalized_to_utc(self):
        self.payload['learners'][0]['events'][0]['effective_at'] = '2026-11-18T14:00:00+02:00'
        self.assertEqual(self.parse()[123][2][0][2], self.at)

    def test_future_dates_are_rejected(self):
        self.payload['learners'][0]['events'][0]['effective_at'] = (self.now + timedelta(seconds=1)).isoformat()
        with self.assertRaisesRegex(CommandError, 'Future'):
            self.parse()

    def test_duplicate_learner_ids_are_rejected(self):
        self.payload['learners'].append(deepcopy(self.payload['learners'][0]))
        with self.assertRaisesRegex(CommandError, 'unique positive'):
            self.parse()

    def test_bad_mode_types_fail_as_validation_errors(self):
        self.payload['learners'][0]['events'][0]['mode'] = []
        with self.assertRaisesRegex(CommandError, 'modes'):
            self.parse()

    def test_repeated_switches_require_a_continuous_verified_sequence(self):
        events = self.payload['learners'][0]['events']
        for offset, previous, mode in ((1, 'lazy', 'live'), (2, 'live', 'lazy')):
            events.append({'previous_mode': previous, 'mode': mode,
                           'effective_at': (self.at + timedelta(days=offset)).isoformat(),
                           'inferred': False, 'evidence': f'Synthetic approval {offset}'})
        self.assertEqual(len(self.parse()[123][2]), 3)
        events[1]['previous_mode'] = 'live'
        with self.assertRaisesRegex(CommandError, 'continuous'):
            self.parse()

    def test_equal_event_instants_are_ambiguous_and_rejected(self):
        events = self.payload['learners'][0]['events']
        events.extend([
            {**events[0], 'previous_mode': 'lazy', 'mode': 'live'},
            {**events[0], 'effective_at': (self.at + timedelta(days=1)).isoformat()},
        ])
        with self.assertRaisesRegex(CommandError, 'distinct instants'):
            self.parse()

    def test_confirmed_recorded_from_start_is_supported_explicitly(self):
        self.payload['learners'][0]['events'][0]['previous_mode'] = 'lazy'
        self.assertEqual(self.parse()[123][2][0][:2], ('lazy', 'lazy'))

    def test_final_history_mode_must_match_current_snapshot(self):
        self.payload['learners'][0]['expected_mode'] = 'live'
        with self.assertRaisesRegex(CommandError, 'final verified'):
            self.parse()


class MigrationScopeTests(TestCase):
    def executor(self, applied=False, plan=None):
        result = MagicMock()
        result.loader.applied_migrations = {('learner_api', '0027_free_course_progress_state')}
        if applied:
            result.loader.applied_migrations.add(repair.TARGET)
        result.migration_plan.return_value = plan if plan is not None else ([] if applied else [
            (SimpleNamespace(app_label=repair.TARGET[0], name=repair.TARGET[1]), False)])
        return result

    def test_only_pending_0028_is_accepted(self):
        self.assertEqual(len(repair.checked_migration_plan(self.executor(), False)), 1)

    def test_previously_installed_0028_is_not_run_again(self):
        self.assertEqual(repair.checked_migration_plan(self.executor(applied=True), True), [])

    def test_unrecorded_or_missing_schema_is_rejected(self):
        for applied, has_history in ((True, False), (False, True)):
            with self.subTest(applied=applied), self.assertRaisesRegex(CommandError, 'disagree'):
                repair.checked_migration_plan(self.executor(applied=applied), has_history)

    def test_other_migrations_are_never_applied_or_reversed(self):
        for backwards in (False, True):
            plan = [(SimpleNamespace(app_label='learner_api', name='0029_future'), backwards)]
            with self.subTest(backwards=backwards), self.assertRaisesRegex(CommandError, 'other than'):
                repair.checked_migration_plan(self.executor(plan=plan), False)

    def test_earlier_migrations_are_not_implicitly_installed(self):
        executor = self.executor()
        executor.loader.applied_migrations = set()
        with self.assertRaisesRegex(CommandError, '0027'):
            repair.checked_migration_plan(executor, False)

    def test_template_cannot_apply_any_changes(self):
        with self.assertRaisesRegex(CommandError, 'read-only'):
            repair.Command().handle(template='unused', manifest=None, apply=True)

    def test_different_database_manifest_is_rejected_before_opening_a_cursor(self):
        connection = MagicMock(vendor='postgresql')
        with patch.object(repair, 'connections', {'default': connection, 'enrolment': connection}), \
                patch.object(repair, 'identity', return_value=('same',)), \
                patch.object(repair, 'target_fingerprint', return_value='actual'), \
                patch.object(repair.Path, 'read_bytes', return_value=b'{}'), \
                patch.object(repair, 'parse_manifest', return_value=('other', {})):
            with self.assertRaisesRegex(CommandError, 'different database'):
                repair.Command(stdout=StringIO()).handle(template=None, manifest='unused', apply=False)
        connection.cursor.assert_not_called()

    def test_direct_and_pooled_fingerprints_identify_the_same_neon_target(self):
        connection = SimpleNamespace()
        for host in ('ep-synthetic.example.neon.tech', 'ep-synthetic-pooler.example.neon.tech'):
            connection.settings_dict = {'HOST': host}
            value = ('postgresql', 'synthetic', host, 'synthetic_owner', '5432')
            with patch.object(repair, 'identity', return_value=value):
                fingerprint = repair.target_fingerprint(connection)
            if '-pooler' not in host:
                direct = fingerprint
            else:
                self.assertEqual(direct, fingerprint)

    def run_command(self, *, apply, preferences, snapshots=None, trigger=True):
        connection = MagicMock(vendor='postgresql')
        connection.settings_dict = {'HOST': 'ep-synthetic.example.neon.tech', 'NAME': 'synthetic'}
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [('synthetic', False)] + ([(None,), (trigger,)] if apply else [])
        executor = self.executor()
        at = datetime(2026, 11, 1, tzinfo=timezone.utc)
        events = [('live', 'lazy', at, False)]
        entries = {123: ('lazy', at, events)}
        patches = [
            patch.object(repair, 'connections', {'default': connection, 'enrolment': connection}),
            patch.object(repair, 'identity', return_value=('same',)),
            patch.object(repair, 'target_fingerprint', return_value='target'),
            patch.object(repair.Path, 'read_bytes', return_value=b'{}'),
            patch.object(repair, 'parse_manifest', return_value=('target', entries)),
            patch.object(repair.transaction, 'atomic', return_value=nullcontext()),
            patch.object(repair, 'snapshot', side_effect=snapshots or [(preferences, {}, False)]),
            patch.object(repair, 'MigrationExecutor', return_value=executor),
        ]
        from contextlib import ExitStack
        with ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            self.command_executor, self.command_cursor = executor, cursor
            repair.Command(stdout=StringIO()).handle(template=None, manifest='unused', apply=apply)

    def test_dry_run_never_runs_migration_or_inserts(self):
        at = datetime(2026, 11, 1, tzinfo=timezone.utc)
        self.run_command(apply=False, preferences={123: ('lazy', at)})
        self.command_executor.migrate.assert_not_called()
        self.command_cursor.executemany.assert_not_called()
        self.command_cursor.execute.assert_any_call('SET TRANSACTION READ ONLY, ISOLATION LEVEL REPEATABLE READ')

    def test_uncovered_learner_aborts_before_migration_or_insert(self):
        at = datetime(2026, 11, 1, tzinfo=timezone.utc)
        with self.assertRaisesRegex(CommandError, 'Recorded learners'):
            self.run_command(apply=True, preferences={123: ('lazy', at), 456: ('lazy', at)})
        self.command_executor.migrate.assert_not_called()
        self.command_cursor.executemany.assert_not_called()

    def test_postwrite_verification_requires_the_table_even_with_no_rows(self):
        at = datetime(2026, 11, 1, tzinfo=timezone.utc)
        preferences = {123: ('lazy', at)}
        with self.assertRaisesRegex(CommandError, 'Post-write verification'):
            self.run_command(apply=True, preferences=preferences, snapshots=[
                (preferences, {}, False), (preferences, {}, False)])

    def test_apply_checks_saved_events_and_enabled_trigger(self):
        at = datetime(2026, 11, 1, tzinfo=timezone.utc)
        preferences = {123: ('lazy', at)}
        snapshots = [(preferences, {}, False), (preferences, {123: [('live', 'lazy', at, False)]}, True)]
        self.run_command(apply=True, preferences=preferences, snapshots=snapshots)
        self.command_executor.migrate.assert_called_once()
        self.assertEqual(self.command_cursor.executemany.call_args.args[1], [(123, 'live', 'lazy', at, False)])
        with self.assertRaisesRegex(CommandError, 'trigger is missing or disabled'):
            self.run_command(apply=True, preferences=preferences, snapshots=snapshots, trigger=False)
