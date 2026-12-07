"""Focused regressions for GET projections that must never repair or provision."""
import inspect
import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from . import certificates, employer_portal, learner_detail, mobile, views


class LearnerDetailReadOnlyTests(SimpleTestCase):
    def test_complete_get_uses_the_read_only_projection(self):
        source = SimpleNamespace(pk=7)
        model = SimpleNamespace(
            all_learners=SimpleNamespace(get=lambda **_kwargs: source),
            DoesNotExist=LookupError,
        )
        request = RequestFactory().get("/learner_api/learner-detail/commercial/7/")
        with patch.dict(learner_detail.SOURCE_MODELS, {"commercial": model}), patch.object(
            learner_detail, "build_learner_detail", return_value={"id": "7"}
        ) as build:
            response = learner_detail.learner_detail.__wrapped__(request, "commercial", 7)
        self.assertEqual(response.status_code, 200)
        build.assert_called_once_with(source, 7, read_only=True)

    def test_read_only_builder_disables_identity_healing(self):
        source = SimpleNamespace(pk=7, programme="")
        with patch.object(learner_detail, "_linked_profile_ids", return_value=(70,)), patch.object(
            learner_detail, "_active_profile_for_source", side_effect=RuntimeError("stop after identity")
        ) as resolve, self.assertRaisesRegex(RuntimeError, "stop after identity"):
            learner_detail.build_learner_detail(source, 7, compact=True, read_only=True)
        resolve.assert_called_once_with(source, 7, heal=False)


class MobileReadOnlyTests(SimpleTestCase):
    def test_missing_profile_keeps_the_established_conflict(self):
        request = SimpleNamespace(mobile_context=(SimpleNamespace(), SimpleNamespace(pk=7), "commercial", None))
        with patch.object(mobile, "build_learner_detail") as build:
            with self.assertRaises(mobile.MobileError) as caught:
                mobile._detail(request)
        self.assertEqual((caught.exception.status, caught.exception.code), (409, "learner_profile_unlinked"))
        build.assert_not_called()

    def test_linked_profile_reads_detail_without_repairs(self):
        source = SimpleNamespace(pk=7)
        profile = SimpleNamespace(pk=70)
        request = SimpleNamespace(mobile_context=(SimpleNamespace(), source, "commercial", profile))
        with patch.object(mobile, "build_learner_detail", return_value={}) as build, patch(
            "quiz_api.policy.visible_learner_attempts", side_effect=lambda value: value
        ):
            self.assertEqual(mobile._detail(request), {})
        build.assert_called_once_with(source, 7, compact=True, read_only=True)


class CertificateReadOnlyTests(SimpleTestCase):
    def test_status_eligibility_uses_read_only_learner_projection(self):
        source = SimpleNamespace(pk=7)
        detail = {"components": []}
        with patch.object(certificates, "_load_source", return_value=source), patch.object(
            certificates, "build_learner_detail", return_value=detail
        ) as build, patch.object(
            certificates, "_learner_progress", return_value={"trackableTotal": 0, "trackableDone": 0}
        ):
            certificates._eligibility("commercial", 7, {"minimumProgress": 80}, read_only=True)
        build.assert_called_once_with(source, 7, read_only=True)

    def test_public_verification_fallback_is_read_only(self):
        source = SimpleNamespace(pk=7)
        with patch.object(certificates, "_load_source", return_value=source), patch.object(
            certificates, "build_learner_detail", return_value={}
        ) as build:
            certificates._snapshot_with_fallbacks({}, "commercial", 7)
        build.assert_called_once_with(source, 7, read_only=True)


class EmployerReadOnlyTests(SimpleTestCase):
    def test_document_projection_never_provisions_schema(self):
        cursor = MagicMock()
        cursor.fetchall.return_value = []
        connection = MagicMock()
        connection.cursor.return_value = nullcontext(cursor)
        with patch.object(employer_portal, "_active_documents", return_value={}), patch(
            "django.db.connections", {"enrolment": connection}
        ), patch(
            "enrolment_api.document_tables.ensure_enrolment_documents_table",
            side_effect=AssertionError("GET provisioned schema"),
        ) as provision:
            result = employer_portal._document_signing_rows_for([("commercial", 7)])
        self.assertEqual(result, {("commercial", 7): []})
        provision.assert_not_called()


class CommercialDirectoryPerformanceTests(SimpleTestCase):
    def test_typed_apprentices_are_filtered_before_bulk_plan_projection(self):
        queryset = MagicMock()
        with patch.object(views, "_commercial_profiles_base", return_value=queryset):
            self.assertIs(views._commercial_profiles_with_plan(), queryset.filter.return_value)
        queryset.filter.assert_called_once()

    def test_explicit_pagination_limits_full_plan_materialisation(self):
        queryset = MagicMock()
        ordered = queryset.order_by.return_value
        ordered.count.return_value = 507
        profiles = [SimpleNamespace(id=index) for index in range(10)]
        ordered.__getitem__.return_value = profiles
        request = RequestFactory().get("/learner_api/commercial-users/", {"page": 2, "page_size": 10})
        plans = {index: [] for index in range(10)}
        with patch.object(views, "_commercial_profiles_with_plan", return_value=queryset), patch.object(
            views, "_commercial_training_plans", return_value=plans
        ) as project_plans, patch.object(
            views, "_profile_commercial_row", side_effect=lambda profile, plan: {"id": str(profile.id)}
        ) as project:
            response = inspect.unwrap(views.commercial_users)(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), {
            "count": 507,
            "results": [{"id": str(index)} for index in range(10)],
            "page": 2,
            "pageSize": 10,
            "hasNext": True,
        })
        ordered.__getitem__.assert_called_once_with(slice(10, 20, None))
        project_plans.assert_called_once_with(list(range(10)), using="enrolment")
        self.assertEqual(project.call_count, 10)

    def test_summary_view_does_not_project_nested_training_plans(self):
        queryset = MagicMock()
        profile = SimpleNamespace(id=7)
        queryset.order_by.return_value = [profile]
        request = RequestFactory().get("/learner_api/commercial-users/", {"view": "summary"})
        with patch.object(views, "_commercial_profiles_summary", return_value=queryset), patch.object(
            views, "_profile_commercial_summary_row", return_value={"id": "7"}
        ) as summary, patch.object(
            views, "_profile_commercial_row", side_effect=AssertionError("loaded full plan")
        ), patch.object(
            views, "_commercial_training_plans", side_effect=AssertionError("loaded nested plan")
        ):
            response = inspect.unwrap(views.commercial_users)(request)
        self.assertEqual(json.loads(response.content), {
            "count": 1,
            "results": [{"id": "7"}],
            "view": "summary",
        })
        summary.assert_called_once_with(profile)
