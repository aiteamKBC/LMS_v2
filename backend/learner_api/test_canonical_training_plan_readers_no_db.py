"""LA-03 current-reader boundaries; no database or external service access."""
import inspect
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from curriculum_api.directory.application import assignment_counts
from curriculum_api.catalogue.domain.values import clean_str
from . import apprenticeship_agreement, learning_plan, training_plan_document
from .models import ApprenticeshipAgreement, TrainingPlanDocument, WrittenAgreement
from .written_agreement import _document_json as written_document_json


class CanonicalTrainingPlanReaderTests(SimpleTestCase):
    def test_live_document_derivations_share_the_canonical_module_reader(self):
        source = SimpleNamespace(pk=101)
        expected = [{"moduleId": "CANONICAL"}]
        for module in (training_plan_document, apprenticeship_agreement):
            with self.subTest(module=module.__name__), patch.object(
                module, "canonical_planned_modules", return_value=expected
            ) as canonical:
                self.assertEqual(module._plan_modules(source), expected)
            canonical.assert_called_once_with(source)

    def test_effective_current_plan_has_no_legacy_or_preset_fallback(self):
        body = inspect.getsource(learning_plan.effective_training_plan)
        self.assertNotIn("stored_training_plan", body)
        self.assertNotIn("get_training_plan", body)
        self.assertNotIn("_effective_plan_ids", body)
        self.assertIn("install_canonical_training_plan_module_ids", body)

    def test_frozen_signed_document_payloads_remain_snapshot_backed(self):
        old_plan = [{"moduleId": "HISTORICAL", "moduleTitle": "Signed module"}]
        training = TrainingPlanDocument(
            id=1, status="active", learning_plan=old_plan,
            programme={}, employment={}, otjh={}, epa={}, contacts={},
        )
        apprenticeship = ApprenticeshipAgreement(
            id=2, status="active", plan_modules=old_plan,
        )
        written = WrittenAgreement(
            id=3, status="active", delivery={"modules": old_plan},
            particulars={}, epa={}, costs={}, contacts={},
        )
        with patch.object(
            learning_plan, "canonical_planned_modules",
            side_effect=AssertionError("frozen serializers must not read live ownership"),
        ):
            self.assertEqual(
                training_plan_document._document_json(training)["learningPlan"], old_plan
            )
            self.assertEqual(
                apprenticeship_agreement._agreement_json(apprenticeship)["planModules"], old_plan
            )
            self.assertEqual(written_document_json(written)["delivery"]["modules"], old_plan)

    def test_curriculum_assignment_counts_default_to_normalized_membership(self):
        modules = [{"id": "CANONICAL"}]
        with patch.object(
            assignment_counts, "attach_module_assignment_counts",
            wraps=assignment_counts.attach_module_assignment_counts,
        ):
            assignment_counts.attach_module_assignment_counts(
                modules,
                clean_str=clean_str,
                load_assignment_counts=lambda: lambda _ids: {"CANONICAL": 99},
                load_status_counts=lambda: lambda _kind, _ids: {
                    "CANONICAL": {"total": 1}
                },
            )
        self.assertEqual(modules[0]["assignments"], 1)
