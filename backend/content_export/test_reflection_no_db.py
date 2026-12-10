"""Curriculum-only reflection requirements and the source form's seven checks."""

import copy
import hashlib
import unittest
from pathlib import Path
from unittest.mock import patch

from . import reflection_policy as policy
from .test_work_no_db import Connection


def payload():
    return {
        "learningReflection": " ".join(["learning"] * 100),
        "claims": [
            {
                "code": "K1",
                "explanation": "Applied the authored standard",
                "before": 2,
                "after": 4,
            }
        ],
        "applicationType": "plan",
        "applicationText": "Apply the learning to the next project.",
        "evidence": [],
        "evidenceConsent": False,
        "selectedBenefits": [policy.BENEFITS[0]],
        "benefitExplanation": "Improve planning and reduce wasted time.",
        "actualTimeHours": 0.5,
        "dateCompleted": "2026-12-02",
        "paidHours": "yes",
        "otjhConfirmed": True,
        "signedDeclaration": True,
    }


class ReflectionPolicyTests(unittest.TestCase):
    def test_port_lineage_tracks_the_actual_source_form_readiness(self):
        roots = (Path(__file__).parents[2] / "frontend", Path("/test-frontend"))
        frontend = next(root for root in roots if root.is_dir())
        form = frontend / "src/components/feature/ReflectionWindow.tsx"
        source = form.read_text(encoding="utf-8")
        block = source[
            source.index("  const wordCount = reflection.trim()") : source.index(
                "  const readiness: Record<TabId, boolean>"
            )
        ]
        self.assertEqual(
            hashlib.sha256(block.encode()).hexdigest(), policy.FORM_READINESS_SHA256
        )

    def checks(self, value, *, codes=None, files=None, required=False):
        return policy.reflection_checks(
            value,
            allowed_ksbs={"K1"} if codes is None else codes,
            files=files or {},
            evidence_required=required,
        )

    def test_all_seven_checks_pass_with_the_source_form_values(self):
        checks = self.checks(payload())
        self.assertEqual(len(checks), 7)
        self.assertTrue(all(row["passed"] for row in checks))
        self.assertRegex(policy.engine(), r"^apprentice-reflection-v1:[0-9a-f]{64}$")

    def test_learning_needs_one_hundred_words_and_claims_must_be_source_codes_with_ratings(
        self,
    ):
        original = payload()
        for change in (
            {"learningReflection": "short"},
            {"claims": []},
            {
                "claims": [
                    {"code": "K2", "explanation": "unknown", "before": 2, "after": 4}
                ]
            },
            {
                "claims": [
                    {
                        "code": "K1",
                        "explanation": "missing rating",
                        "before": None,
                        "after": 4,
                    }
                ]
            },
            {"claims": original["claims"] * 2},
        ):
            value = copy.deepcopy(original) | change
            self.assertFalse(all(row["passed"] for row in self.checks(value)))
        value = original | {"claims": []}
        self.assertTrue(all(row["passed"] for row in self.checks(value, codes=set())))

    def test_private_evidence_requires_owned_files_and_permission(self):
        value = payload() | {"evidence": ["file1"]}
        self.assertFalse(self.checks(value, files={"file1": {}})[3]["passed"])
        value["evidenceConsent"] = True
        self.assertFalse(self.checks(value)[3]["passed"])
        self.assertTrue(self.checks(value, files={"file1": {}})[3]["passed"])
        self.assertFalse(self.checks(payload(), required=True)[3]["passed"])

    def test_invalid_date_hours_benefits_or_declarations_cannot_pass(self):
        for change in (
            {"dateCompleted": "invalid"},
            {"actualTimeHours": float("nan")},
            {"actualTimeHours": -1},
            {"selectedBenefits": ["invented"]},
            {"otjhConfirmed": False},
            {"signedDeclaration": False},
        ):
            self.assertFalse(
                all(row["passed"] for row in self.checks(payload() | change))
            )
        # The source form permits zero recorded hours and a paid-hours 'no'.
        # These declarations alone do not award eligible or official OTJ hours.
        self.assertTrue(
            all(
                row["passed"]
                for row in self.checks(
                    payload() | {"actualTimeHours": 0, "paidHours": "no"}
                )
            )
        )

    def test_requirements_read_authored_curriculum_only_and_do_not_invent_ksbs(self):
        with patch(
            "learner_api.booking_calendar.booking_calendar_payload",
            return_value={"today": "2026-12-02"},
        ):
            result = policy.requirements(
                Connection(),
                {"id": "m1"},
                {"id": "c1", "expected_otjh": 1.5, "workplace_evidence_required": True},
            )
        self.assertEqual(result["ksbs"], [])
        self.assertTrue(result["evidence_required"])
        self.assertEqual(result["expected_otjh"], 1.5)
        self.assertFalse(result["official_otjh_awarded"])


if __name__ == "__main__":
    unittest.main()
