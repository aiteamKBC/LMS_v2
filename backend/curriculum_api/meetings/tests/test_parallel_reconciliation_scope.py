"""Synthetic canonical reconciliation regressions; no database/network access."""
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from django.test import SimpleTestCase
from curriculum_api.attendance.application import parallel_attendance_register as service


class ScopedParallelReconciliationTests(SimpleTestCase):
    def run_reconcile(self, *, scope=(10,), decision='', deleted=False, already=False, decision_source='ORIGINAL'):
        profile = SimpleNamespace(id=10, enrolment_id=100, email='learner@example.invalid', full_name='Synthetic')
        occurrences, sessions, register, raw, profiles, decisions = [MagicMock() for _ in range(6)]
        occurrences.objects.using.return_value.filter.return_value.values.side_effect = [
            [{'id': 'GUEST', 'live_session_id': 'SERIES-G', 'attendance_report_id': 'REPORT', 'status': 'active'}],
            [{'id': 'ORIGINAL', 'live_session_id': 'SERIES-O'}]]
        sessions.objects.using.return_value.filter.return_value.values_list.return_value = [('SERIES-G', 'MODULE-G')]
        manager = register.objects.using.return_value
        manager.filter.return_value.values.return_value = []
        manager.filter.return_value.exclude.return_value.exists.return_value = False
        saved = MagicMock(attendance_status='present' if already else 'absent', attendance_basis='parallel' if already else 'teams',
            parallel_source_occurrence_id='GUEST' if already else None,
            parallel_source_module_id='MODULE-G' if already else None,
            teams_attendance_status='absent', attended_seconds=0)
        manager.select_for_update.return_value.filter.return_value.first.return_value = saved
        raw.objects.using.return_value.filter.return_value.values.return_value = [{'occurrence_id': 'GUEST', 'email': profile.email}]
        profiles.objects.using.return_value.annotate.return_value.filter.return_value.only.return_value = [profile]
        profiles.objects.using.return_value.filter.return_value.only.return_value = [profile]
        decisions.objects.using.return_value.filter.return_value.values.return_value = [
            {'learner_profile_id': 10, 'source_id': decision_source, 'status': decision, 'is_deleted': deleted}]
        with ExitStack() as stack:
            for name, value in [('LiveSessionOccurrence', occurrences), ('LiveSession', sessions),
                                ('LiveSessionLearnerAttendance', register), ('LiveSessionAttendance', raw), ('LearnerProfile', profiles)]:
                stack.enter_context(patch.object(service, name, value))
            stack.enter_context(patch('coach_api.models.CoachAttendanceSourceAdjustment', decisions))
            stack.enter_context(patch.object(service.transaction, 'atomic', return_value=nullcontext()))
            stack.enter_context(patch.object(service, 'assigned_module_ids_by_profile', return_value={10: {'MODULE-O'}}))
            stack.enter_context(patch.object(service, 'equivalent_alternatives_by_occurrence',
                return_value={'GUEST': [{'id': 'ORIGINAL', 'moduleCatalogueId': 'MODULE-O'}]}))
            changed = service.reconcile_parallel_attendance(['GUEST'], database='default', learner_profile_ids=scope)
        return changed, saved, manager

    def test_positive_coach_decision_allows_verified_credit_without_rewriting_raw_teams(self):
        changed, row, manager = self.run_reconcile(decision='present')
        self.assertEqual(changed, 1)
        self.assertEqual(row.attendance_status, 'present')
        self.assertEqual(row.attendance_basis, 'parallel')
        self.assertEqual(row.teams_attendance_status, 'absent')
        self.assertEqual(row.attended_seconds, 0)
        self.assertNotIn('teams_attendance_status', row.save.call_args.kwargs['update_fields'])
        manager.create.assert_not_called()

    def test_absent_and_deleted_coach_decisions_remain_authoritative(self):
        for status, deleted in [('absent', False), ('present', True)]:
            changed, row, _ = self.run_reconcile(decision=status, deleted=deleted)
            self.assertEqual(changed, 0)
            row.save.assert_not_called()

    def test_scope_cannot_update_other_learners_and_empty_scope_is_noop(self):
        for scope in [(), (20,)]:
            changed, row, manager = self.run_reconcile(scope=scope)
            self.assertEqual(changed, 0)
            row.save.assert_not_called()
            manager.create.assert_not_called()

    def test_repeat_is_noop_including_timestamp(self):
        changed, row, _ = self.run_reconcile(already=True, decision='present')
        self.assertEqual(changed, 0)
        row.save.assert_not_called()

    def test_deleted_or_absent_guest_blocks_recovery_even_with_verified_raw_teams(self):
        for source in ('GUEST', 'GUEST:MODULE-G'):
            for status, deleted in [('', True), ('absent', False)]:
                with self.subTest(source=source, status=status, deleted=deleted):
                    changed, row, manager = self.run_reconcile(
                        decision_source=source, decision=status, deleted=deleted)
                    self.assertEqual(changed, 0)
                    row.save.assert_not_called()
                    manager.create.assert_not_called()
