import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from .models import DeepDiveRecord
from .views import _bil_overrides, _serialize, deep_dive_record_detail


class DeepDiveBilTests(SimpleTestCase):
    def test_bil_decision_preserves_other_overrides_and_can_reset_to_source(self):
        original = {"progress": {"riskRating": "Amber"}}
        with_bil = _bil_overrides(original, False)

        self.assertEqual(with_bil["progress"], original["progress"])
        self.assertEqual(with_bil["compliance"], {"bilRecord": False})
        self.assertEqual(_bil_overrides(with_bil, None), original)
        self.assertNotIn("compliance", original)

        with self.assertRaises(ValueError):
            _bil_overrides(original, "yes")

    def test_response_distinguishes_aptem_source_from_quality_edit(self):
        record = DeepDiveRecord(
            identity_key="lms:1", full_name="Example Learner", lms_learner_id=1,
            operational_overrides={"compliance": {"bilRecord": False}},
        )
        context = {"1": {"operational": {"compliance": {"bilRecord": True}}}}

        compliance = _serialize(record, context)["operational"]["compliance"]

        self.assertEqual(compliance, {
            "bilRecord": False, "bilSource": True, "bilOverridden": True,
        })
        record.operational_overrides = {}
        self.assertEqual(_serialize(record, context)["operational"]["compliance"], {
            "bilRecord": True, "bilSource": True, "bilOverridden": False,
        })
        context["1"]["operational"]["compliance"]["bilRecord"] = False
        self.assertEqual(_serialize(record, context)["operational"]["compliance"], {
            "bilRecord": False, "bilSource": False, "bilOverridden": False,
        })
        context["1"]["operational"]["compliance"]["bilRecord"] = None
        self.assertEqual(_serialize(record, context)["operational"]["compliance"], {
            "bilRecord": None, "bilSource": None, "bilOverridden": False,
        })

    def test_staff_patch_saves_bil_without_erasing_other_edits(self):
        record = DeepDiveRecord(
            identity_key="lms:1", full_name="Example Learner", lms_learner_id=1,
            operational_overrides={"progress": {"riskRating": "Amber"}},
        )
        context = {"1": {"operational": {"compliance": {"bilRecord": True}}}}

        def send(patch_body):
            request = RequestFactory().patch(
                "/coach_api/qms/deep-dive/records/1/",
                data=json.dumps({"expectedVersion": record.version, **patch_body}),
                content_type="application/json",
            )
            return deep_dive_record_detail(request, record.id)

        with (
            patch("login.permissions.authenticate_request", return_value=SimpleNamespace(role="staff")),
            patch("qms_api.views.DeepDiveRecord.objects.get", return_value=record),
            patch("qms_api.views._lms_context", return_value=context),
            patch.object(record, "save") as save,
        ):
            self.assertEqual(send({"bilRecord": False}).status_code, 200)
            self.assertEqual(record.operational_overrides, {
                "progress": {"riskRating": "Amber"}, "compliance": {"bilRecord": False},
            })
            self.assertEqual(send({"operational": {"progress": {"riskRating": "Green"}}}).status_code, 200)
            self.assertEqual(record.operational_overrides, {
                "progress": {"riskRating": "Green"}, "compliance": {"bilRecord": False},
            })
            self.assertEqual(send({"bilRecord": None}).status_code, 200)
            self.assertEqual(record.operational_overrides, {"progress": {"riskRating": "Green"}})
            self.assertEqual(save.call_count, 3)

        learner_request = RequestFactory().patch(
            "/coach_api/qms/deep-dive/records/1/",
            data=json.dumps({"expectedVersion": record.version, "bilRecord": True}),
            content_type="application/json",
        )
        with patch("login.permissions.authenticate_request", return_value=SimpleNamespace(role="learner")):
            self.assertEqual(deep_dive_record_detail(learner_request, record.id).status_code, 403)
