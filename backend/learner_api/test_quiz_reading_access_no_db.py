"""Reading access for a learner and an admin studying their linked enrolment."""
import json
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase

from . import quiz_reading


class QuizReadingLinkedAdminTests(SimpleTestCase):
    quiz_id = 12
    learner_id = 7

    def setUp(self):
        self.factory = RequestFactory()
        self.account = SimpleNamespace(
            id=5, role="admin", subject_type="staff", subject_id=29,
            email="admin@example.invalid",
        )
        self.auth = patch("login.permissions.authenticate_request", return_value=self.account)
        self.auth.start()
        self.addCleanup(self.auth.stop)
        self.gate = patch("login.permissions._auth_gate_enabled", return_value=True)
        self.gate.start()
        self.addCleanup(self.gate.stop)
        self.linked = patch(
            "login.learner_enrolment.existing_learner_record",
            return_value=SimpleNamespace(pk=self.learner_id),
        )
        self.linked_lookup = self.linked.start()
        self.addCleanup(self.linked.stop)
        self.audit = patch("login.permissions.audit_admin_learner_action")
        self.audit_action = self.audit.start()
        self.addCleanup(self.audit.stop)

    def request(self, *, learner_id=None, action="generate", method="POST"):
        learner_id = self.learner_id if learner_id is None else learner_id
        url = f"/learner_api/quizzes/{self.quiz_id}/reading/?kind=commercial&learnerId={learner_id}&attempt=1"
        if method == "GET":
            request = self.factory.get(url)
        else:
            request = self.factory.post(url, json.dumps({"action": action}), content_type="application/json")
        return quiz_reading.quiz_reading(request, self.quiz_id)

    def row(self, material=None):
        return SimpleNamespace(
            id=31, pk=31, quiz_ref=str(self.quiz_id), attempt=1,
            component_title="AI reading — Quiz",
            feedback=json.dumps(material or {"title": "Review", "sections": []}),
            started_at=None, submitted_at=None, time_taken=None, verified_seconds=None,
            save=Mock(), refresh_from_db=Mock(),
        )

    def test_linked_admin_generates_reading_for_saved_attempt(self):
        profile = SimpleNamespace()
        attempt = SimpleNamespace(attempt=1, module_title="Module", week_title="Week")
        material = {"title": "Review", "sections": [], "_generationVersion": quiz_reading.READING_GENERATION_VERSION}
        with patch.object(quiz_reading, "_request_context", return_value=("commercial", str(self.learner_id), profile, attempt)), \
             patch.object(quiz_reading, "_reading_row", return_value=None), \
             patch.object(quiz_reading, "_fetch_quiz", return_value={"title": "Quiz"}), \
             patch.object(quiz_reading, "_generate_material", return_value=material) as generate, \
             patch.object(quiz_reading, "save_progress_record", return_value=self.row(material)) as save:
            response = self.request()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(json.loads(response.content)["material"], material)
        generate.assert_called_once_with({"title": "Quiz"}, attempt)
        save.assert_called_once()
        self.audit_action.assert_called_once()

    def test_linked_admin_can_read_and_complete_their_reading(self):
        row = self.row()
        profile = SimpleNamespace(training_plan_progress=[], save=Mock(), refresh_from_db=Mock())
        attempt = SimpleNamespace(attempt=1)
        context = ("commercial", str(self.learner_id), profile, attempt)
        started = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)
        tracking = {
            "sessionId": "session-1", "startedAt": started, "verifiedSeconds": 60,
            "claimedSeconds": 60, "serverSessionSeconds": 60,
            "source": "server", "calculation": "visible_page",
        }
        with patch.object(quiz_reading, "_request_context", return_value=context), \
             patch.object(quiz_reading, "_reading_row", return_value=row), \
             patch.object(quiz_reading, "verify_tracking_session", return_value=tracking), \
             patch.object(quiz_reading, "tracking_session_already_used", return_value=False), \
             patch.object(quiz_reading.transaction, "atomic", return_value=nullcontext()), \
             patch.object(quiz_reading, "LearnerProgressEntry") as entry, \
             patch.object(quiz_reading, "completed_hours_from_progress", return_value=1), \
             patch.object(quiz_reading.timezone, "now", return_value=started):
            entry.objects.using.return_value.select_for_update.return_value.get.return_value = row
            read = self.request(method="GET")
            complete = self.request(action="complete")
        self.assertEqual(read.status_code, 200)
        self.assertEqual(complete.status_code, 200)
        self.assertTrue(json.loads(complete.content)["completed"])
        row.save.assert_called_once()
        profile.save.assert_called_once()

    def test_admin_cannot_generate_for_another_learner(self):
        with patch.object(quiz_reading, "_request_context") as context, \
             patch.object(quiz_reading, "_generate_material") as generate:
            for method in ("GET", "POST"):
                with self.subTest(method=method):
                    response = self.request(learner_id=8, method=method)
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(json.loads(response.content)["code"], "read_only_learner_view")
        context.assert_not_called()
        generate.assert_not_called()

    def test_admin_without_linked_record_cannot_generate(self):
        self.linked_lookup.return_value = None
        with patch.object(quiz_reading, "_request_context") as context:
            response = self.request()
        self.assertEqual(response.status_code, 403)
        context.assert_not_called()

    def test_staff_viewer_remains_read_only(self):
        self.account.role = "staff"
        with patch.object(quiz_reading, "_request_context") as context:
            response = self.request()
        self.assertEqual(response.status_code, 403)
        context.assert_not_called()

    def test_existing_staff_ownership_check_is_unchanged(self):
        from login.permissions import staff_owns_learner

        self.account.role = "staff"
        self.assertTrue(staff_owns_learner(self.account, self.learner_id))
        self.account.role = "admin"
        self.assertFalse(staff_owns_learner(self.account, self.learner_id))

    def test_ordinary_learner_can_still_read_their_own_material(self):
        self.account.role = "learner"
        self.account.subject_type = "learner"
        self.account.subject_id = self.learner_id
        with patch.object(quiz_reading, "_request_context", return_value=("commercial", str(self.learner_id), Mock(), Mock())), \
             patch.object(quiz_reading, "_reading_row", return_value=self.row()):
            response = self.request(method="GET")
        self.assertEqual(response.status_code, 200)
        self.linked_lookup.assert_not_called()

    def test_personal_course_preview_still_refuses_generation(self):
        from . import personal_learning_quiz_reading

        request = self.factory.post("/learner_api/quizzes/12/reading/?attempt=1")
        context = {"mode": "preview", "id": "pl.5.preview.MOD", "account_id": 5, "module_id": "MOD"}
        with patch("learner_api.personal_learning.ensure_open"), \
             patch.object(personal_learning_quiz_reading, "component_for"), \
             patch.object(quiz_reading, "_generate_material") as generate:
            with self.assertRaises(PermissionError):
                personal_learning_quiz_reading.reading_request(
                    request, context, {}, self.quiz_id, {"attempt": "1"}, {"action": "generate"},
                )
        generate.assert_not_called()
