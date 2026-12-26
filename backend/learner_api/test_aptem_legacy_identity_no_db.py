"""Static safety contracts for deleted Aptem-table replacement SQL."""

from pathlib import Path

from django.test import SimpleTestCase

from .aptem_identity import (
    ADMIN_EVIDENCE_IDENTITY_CTES,
    APTEM_IDENTITY_CTES,
    CURRENT_APTEM_IDENTITY_CTE,
)


class AptemIdentitySqlTests(SimpleTestCase):
    def test_current_identity_uses_normalized_learner_curriculum_and_coach(self):
        self.assertIn('FROM "Learner".learners', CURRENT_APTEM_IDENTITY_CTE)
        self.assertIn('curriculum.programmes', CURRENT_APTEM_IDENTITY_CTE)
        self.assertIn('curriculum.groups', CURRENT_APTEM_IDENTITY_CTE)
        self.assertIn('curriculum.coaches', CURRENT_APTEM_IDENTITY_CTE)
        self.assertIn('l.planned_hours', CURRENT_APTEM_IDENTITY_CTE)
        self.assertIn('l.target_hours', CURRENT_APTEM_IDENTITY_CTE)
        self.assertIn('l.completed_hours', CURRENT_APTEM_IDENTITY_CTE)

    def test_historical_rows_cannot_override_current_identity(self):
        self.assertNotIn('"Learner".aptem_historical_identities', APTEM_IDENTITY_CTES)
        self.assertIn('FROM "LMS".non_active_users non_active', APTEM_IDENTITY_CTES)
        self.assertIn(
            'FULL OUTER JOIN kbc_quality_reporting.aptem_reporting_legacy_attributes reporting',
            APTEM_IDENTITY_CTES,
        )
        self.assertIn('"LMS".non_active_users', APTEM_IDENTITY_CTES)
        self.assertIn('NOT EXISTS', APTEM_IDENTITY_CTES)

    def test_admin_eligibility_is_explicit(self):
        self.assertIn("('active', 'delivery')", ADMIN_EVIDENCE_IDENTITY_CTES)
        self.assertIn("= 'completed'", ADMIN_EVIDENCE_IDENTITY_CTES)

    def test_supported_runtime_files_do_not_name_deleted_tables(self):
        backend = Path(__file__).resolve().parents[1]
        files = [
            'learner_api/aptem_status.py',
            'learner_api/historical_evidence.py',
            'learner_api/legacy_assignments.py',
            'learner_api/management/commands/sync_aptem_learner_details.py',
            'login/admin_evidence.py',
            'login/evidence_classification/api/assignment_views.py',
            'login/evidence_classification/api/document_views.py',
            'login/evidence_classification/api/learner_views.py',
            'login/evidence_classification/api/report_views.py',
            'login/evidence_classification/api/responses.py',
            'login/evidence_classification/domain/classification_rules.py',
            'login/evidence_classification/infrastructure/evidence_reads.py',
            'login/evidence_classification/infrastructure/report_sources.py',
            'audit_api/actual_hours/journal_hours.py',
            'audit_api/last_audit_ledger_views.py',
            'audit_api/mirror_ledger/api/activity_views.py',
            'audit_api/mirror_ledger/api/attendance_views.py',
            'audit_api/mirror_ledger/api/cohort_views.py',
            'audit_api/mirror_ledger/api/health_views.py',
            'audit_api/mirror_ledger/domain/attendance_sheet.py',
            'audit_api/mirror_ledger/domain/ledger_payloads.py',
            'audit_api/mirror_ledger/domain/ledger_values.py',
            'audit_api/mirror_ledger/infrastructure/mirror_tables.py',
            'audit_api/learner_match_ledger_views.py',
            'audit_api/manual_ledger_views.py',
            'audit_api/manual_ledger/api/document_views.py',
            'audit_api/manual_ledger/api/ledger_views.py',
            'audit_api/manual_ledger/api/quiz_pair_views.py',
            'audit_api/manual_ledger/api/summary_views.py',
            'audit_api/manual_ledger/api/group_views.py',
            'audit_api/manual_ledger/api/activity_ledger_views.py',
            'audit_api/manual_ledger/api/import_views.py',
            'audit_api/manual_ledger/api/row_views.py',
            'audit_api/manual_ledger/domain/ledger_rules.py',
            'audit_api/manual_ledger/domain/ledger_values.py',
            'audit_api/manual_ledger/domain/row_payloads.py',
            'audit_api/manual_ledger/domain/row_validation.py',
            'audit_api/manual_ledger/infrastructure/activity_participants.py',
            'audit_api/manual_ledger/infrastructure/import_candidates.py',
            'audit_api/manual_ledger/infrastructure/ledger_documents.py',
            'audit_api/manual_ledger/infrastructure/ledger_reads.py',
            'audit_api/manual_ledger/infrastructure/ledger_tables.py',
            'audit_api/match_ledger/api/annotation_views.py',
            'audit_api/match_ledger/api/ledger_views.py',
            'audit_api/match_ledger/api/overlay_views.py',
            'audit_api/match_ledger/domain/contract_dates.py',
            'audit_api/match_ledger/domain/overlay_values.py',
            'audit_api/match_ledger/domain/profile_values.py',
            'audit_api/match_ledger/domain/session_matching.py',
            'audit_api/match_ledger/domain/structure_mapping.py',
            'audit_api/match_ledger/domain/value_parsing.py',
            'audit_api/match_ledger/infrastructure/annotation_store.py',
            'audit_api/match_ledger/infrastructure/contract_files.py',
            'audit_api/match_ledger/infrastructure/ledger_source.py',
            'audit_api/match_ledger/infrastructure/overlay_store.py',
            'audit_api/match_ledger/infrastructure/profile_sources.py',
            'audit_api/management/commands/reconcile_monthly_logs.py',
            'audit_api/management/commands/sync_last_audit_aptem_learners.py',
            'manual_audit_api/plan_views.py',
            'manual_audit_api/plan/api/activity_views.py',
            'manual_audit_api/plan/api/group_views.py',
            'manual_audit_api/plan/api/learner_views.py',
            'manual_audit_api/plan/api/progress_views.py',
            'manual_audit_api/plan/api/request_body.py',
            'manual_audit_api/plan/api/training_plan_views.py',
            'manual_audit_api/plan/domain/plan_inputs.py',
            'manual_audit_api/plan/domain/plan_payloads.py',
            'manual_audit_api/plan/infrastructure/month_sync.py',
            'manual_audit_api/plan/infrastructure/plan_reads.py',
            'manual_audit_api/plan/infrastructure/progress_store.py',
            'manual_audit_api/plan_pickers.py',
            'manual_audit_api/picker_sources/api/aptem_views.py',
            'manual_audit_api/picker_sources/api/assignment_views.py',
            'manual_audit_api/picker_sources/api/attendance_views.py',
            'manual_audit_api/picker_sources/api/material_views.py',
            'manual_audit_api/picker_sources/domain/picker_values.py',
            'manual_audit_api/picker_sources/infrastructure/attendance_source.py',
            'manual_audit_api/picker_sources/infrastructure/plan_members.py',
            'manual_audit_api/match_ledger_views.py',
            'manual_audit_api/match_ledger/api/annotation_views.py',
            'manual_audit_api/match_ledger/api/overlay_views.py',
            'manual_audit_api/match_ledger/api/override_views.py',
            'manual_audit_api/match_ledger/api/profile_views.py',
            'manual_audit_api/match_ledger/domain/contract_dates.py',
            'manual_audit_api/match_ledger/domain/hours_overrides.py',
            'manual_audit_api/match_ledger/domain/overlay_values.py',
            'manual_audit_api/match_ledger/domain/profile_dates.py',
            'manual_audit_api/match_ledger/domain/profile_values.py',
            'manual_audit_api/match_ledger/domain/value_parsing.py',
            'manual_audit_api/match_ledger/infrastructure/annotation_store.py',
            'manual_audit_api/match_ledger/infrastructure/contract_signatures.py',
            'manual_audit_api/match_ledger/infrastructure/hours_store.py',
            'manual_audit_api/match_ledger/infrastructure/overlay_store.py',
            'manual_audit_api/match_ledger/infrastructure/profile_dates_store.py',
            'manual_audit_api/match_ledger/infrastructure/profile_sources.py',
        ]
        for relative in files:
            with self.subTest(file=relative):
                source = (backend / relative).read_text(encoding='utf-8')
                self.assertNotIn('Aptem_users', source)

