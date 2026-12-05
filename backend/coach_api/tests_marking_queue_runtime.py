"""Production-safety regression tests for the Coach marking queue."""

from __future__ import annotations

import re
import json
import uuid
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.db import DatabaseError, IntegrityError, connections, transaction
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from learner_api.models import EnrolmentUser, LearnerProfile, PlacementCoach, PlacementProgramme, StaffUser
from login.identity import ensure_account
from login.models import LoginAccount, LoginSession
from login.sessions import COOKIE_NAME, issue_session
from .tests_support.transaction_cases import CoachTransactionTestCase


DDL_PATTERN = re.compile(
    r"\b(?:create\s+(?:schema|table|index)|alter\s+table|drop\s+(?:schema|table|index))\b",
    re.IGNORECASE,
)


class CoachMarkingQueueRuntimeTests(CoachTransactionTestCase):
    databases = {"default", "enrolment"}

    def setUp(self):
        # Real middleware releases request connections. Persist fixtures in
        # autocommit rather than holding TestCase's outer atomic transaction.
        self._submission_ids = []
        self._read_model_ids = []
        self._learners = {}
        self._programme = None
        self._other_coach = None
        self.client = Client(SERVER_NAME="localhost")
        email = f"marking-{uuid.uuid4().hex[:10]}@kbc.invalid"
        self.coach = PlacementCoach.objects.create(
            id=f"marking-{uuid.uuid4()}", name="Test Coach", email=email, status="active",
        )
        self.staff = StaffUser.objects.create(
            username=email.split("@", 1)[0],
            email=email,
            position="Caseowner",
            access="coach",
            type="Admin",
            status="FullUser",
        )
        self.account, _ = ensure_account("staff", self.staff.id, subject=self.staff)
        token, _session, _ttl = issue_session(self.account)
        self.client.cookies[COOKIE_NAME] = token

    def _learner(self, key="101", *, kind="apprenticeship"):
        if key not in self._learners:
            if self._programme is None:
                self._programme = PlacementProgramme.objects.create(
                    programme_id=f"marking-{uuid.uuid4()}", name="Test Programme")
            coach = self.coach
            if key == "999":
                if self._other_coach is None:
                    self._other_coach = PlacementCoach.objects.create(
                        id=f"marking-other-{uuid.uuid4()}", name="Other Coach",
                        email=f"other-{uuid.uuid4()}@example.invalid", status="active")
                coach = self._other_coach
            email = f"learner-{uuid.uuid4()}@example.invalid"
            source = EnrolmentUser.all_learners.create(
                username="Test Learner", email=email, learner_type=kind,
                programme_id=self._programme.pk, status="FullUser", type="User")
            profile = LearnerProfile.objects.create(
                id=2**33 + uuid.uuid4().int % 2**30,
                full_name="Test Learner", email=email, learner_type=kind,
                lifecycle_status="active", enrolment_id=source.pk, uuid=source.uuid,
                programme_id=self._programme.pk, coach_id=coach.pk)
            self._learners[key] = (source, profile)
        return self._learners[key]

    def _insert_submission(
        self,
        learner_id="101",
        *,
        status="submitted_for_tutor_review",
        submitted_at=None,
        learner_name="Test Learner",
        submission_id=None,
    ):
        source, profile = self._learner(str(learner_id))
        submission_id = submission_id or uuid.uuid4()
        submitted_at = submitted_at or timezone.now()
        with connections["enrolment"].cursor() as cursor:
            cursor.execute(
                """
                insert into "Learner".learning_reflection_submissions (
                    id, learner_kind, learner_id, legacy_enrolment_id, learner_name, activity_type,
                    activity_id, learning_reflection, status, submitted_at
                ) values (%s, %s, %s, %s, %s, 'reflection', %s, %s, %s, %s)
                """,
                [
                    submission_id,
                    profile.learner_type,
                    profile.pk,
                    str(source.pk),
                    learner_name,
                    f"component-{submission_id}",
                    "Test reflection",
                    status,
                    submitted_at,
                ],
            )
        self._submission_ids.append(submission_id)
        return submission_id

    def tearDown(self):
        # Reflection rows and canonical identities are unmanaged; the shared
        # transaction fixture flushes only managed Coach tables.
        if self._submission_ids:
            with connections["enrolment"].cursor() as cursor:
                cursor.execute(
                    'delete from "Learner".learning_reflection_submissions where id = any(%s)',
                    [self._submission_ids],
                )
        from read_models.models import ReadModel
        ReadModel.objects.filter(pk__in=self._read_model_ids).delete()
        LoginSession.objects.filter(account_id=self.account.id).delete()
        LoginAccount.objects.filter(id=self.account.id).delete()
        StaffUser.objects.filter(id=self.staff.id).delete()
        with connections["enrolment"].cursor() as cursor:
            for source, profile in self._learners.values():
                cursor.execute('DELETE FROM "Learner".reviews WHERE learner_id=%s', [profile.pk])
                cursor.execute('DELETE FROM "Learner".learners WHERE id=%s', [profile.pk])
                cursor.execute('DELETE FROM enrolment."Created_users" WHERE id=%s', [source.pk])
        PlacementCoach.objects.filter(pk=self.coach.pk).delete()
        if self._other_coach is not None:
            PlacementCoach.objects.filter(pk=self._other_coach.pk).delete()
        if self._programme is not None:
            PlacementProgramme.objects.filter(pk=self._programme.pk).delete()
        super().tearDown()

    def test_directory_metrics_execute_with_canonical_review_ownership(self):
        from .views import coach_performance_metrics_by_coach, REVIEW_TYPES
        from .read_model import MODEL_KEY, SCOPE_TYPE
        from .services.dashboard.service import CoachDashboardService
        from read_models.models import ReadModel

        _, owned = self._learner("101")
        _, other = self._learner("999")
        LearnerProfile.objects.filter(pk__in=[owned.pk, other.pk]).update(programme_status="Active")
        today = timezone.localdate()
        recent = timezone.now() - timedelta(days=7)
        progress = sorted(REVIEW_TYPES['progress-review'])[0]
        monthly = sorted(REVIEW_TYPES['monthly-coaching'])[0]
        with connections['enrolment'].cursor() as cursor:
            for owner, kind, status in (
                (owned.pk, progress, 'Completed'), (owned.pk, progress, 'Scheduled'),
                (owned.pk, monthly, 'Completed'), (other.pk, progress, 'Completed'),
            ):
                cursor.execute('''INSERT INTO "Learner".reviews
                    (learner_id, review_type, status, planned_scheduled_date, completed_date)
                    VALUES (%s,%s,%s,%s,%s)''',
                    [owner, kind, status, recent, recent if status == 'Completed' else None])
        submission = self._insert_submission()
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('''UPDATE "Learner".learning_reflection_submissions
                SET activity_type='assignment' WHERE id=%s''', [submission])
        for coach in (self.coach, self._other_coach):
            model = ReadModel.objects.create(
                model_key=MODEL_KEY, scope_type=SCOPE_TYPE, scope_id=coach.email,
                schema_version=CoachDashboardService.SCHEMA_VERSION, status='ready',
                payload={'learners': [{'enrollmentStatus': 'active',
                    'attendanceRateAvailable': True, 'attendanceRate': 80, 'otjhRagStatus': 'on-track'}]})
            self._read_model_ids.append(model.pk)
        # No transport/query mock: missing relations or invalid joins must fail.
        result = coach_performance_metrics_by_coach(
            {self.coach.email, self._other_coach.email}, today=today)
        metrics = result[self.coach.email]
        self.assertTrue(metrics['available'])
        self.assertEqual(metrics['attendanceRate'], 80)
        self.assertEqual(metrics['progressReviewRate'], 50)
        self.assertEqual(metrics['completedReviews'], 2)
        self.assertEqual(metrics['progressReviews'], {'required': 2, 'completed': 1, 'overdue': 1})
        self.assertEqual(metrics['monthlyCoaching'], {'required': 1, 'completed': 1, 'overdue': 0})
        self.assertEqual(metrics['pendingMarking'], 1)
        self.assertEqual(metrics['otjh'], {'onTrack': 1, 'needAttention': 0, 'atRisk': 0})
        self.assertEqual(result[self._other_coach.email]['completedReviews'], 1)
        self.assertEqual(result[self._other_coach.email]['pendingMarking'], 0)

    @patch("coach_api.views.LearnerProfile.objects.annotate")
    def test_missing_canonical_coach_is_forbidden_before_queue_reads(self, annotate):
        PlacementCoach.objects.filter(pk=self.coach.pk).delete()
        response = self.client.get("/coach_api/coach/marking-queue")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], "coach_identity_unavailable")
        annotate.assert_not_called()
        # Request cleanup must leave later queries usable, including teardown.
        self.assertTrue(LoginAccount.objects.filter(pk=self.account.pk).exists())

    def test_get_executes_no_schema_ddl(self):
        submission_id = self._insert_submission()

        with CaptureQueriesContext(connections["enrolment"]) as captured:
            response = self.client.get("/coach_api/coach/marking-queue")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item["id"] for item in response.json()["items"]],
            [str(submission_id)],
        )
        ddl = [query["sql"] for query in captured.captured_queries if DDL_PATTERN.search(query["sql"])]
        self.assertEqual(ddl, [], f"Coach GET executed schema-changing SQL: {ddl}")

    def test_patch_executes_dml_only(self):
        submission_id = self._insert_submission()

        with CaptureQueriesContext(connections["enrolment"]) as captured:
            response = self.client.patch(
                f"/coach_api/coach/marking-queue/{submission_id}",
                data=json.dumps({"decision": "accepted"}),
                content_type="application/json",
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "accepted")
        sql = [query["sql"] for query in captured.captured_queries]
        self.assertTrue(any("update" in statement.lower() for statement in sql))
        self.assertFalse(any(DDL_PATTERN.search(statement) for statement in sql))

    def test_ownership_filter_is_applied_in_sql(self):
        owned_id = self._insert_submission("101")
        self._insert_submission("999")

        with CaptureQueriesContext(connections["enrolment"]) as captured:
            response = self.client.get("/coach_api/coach/marking-queue")

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.json()["items"]], [str(owned_id)])
        queue_sql = [
            query["sql"].lower()
            for query in captured.captured_queries
            if "learning_reflection_submissions" in query["sql"]
        ]
        self.assertTrue(queue_sql)
        self.assertTrue(all("learner_id = any" in statement for statement in queue_sql))

    def test_pagination_is_deterministic_and_page_size_is_bounded(self):
        submitted_at = timezone.now() - timedelta(days=1)
        ids = [
            uuid.UUID("00000000-0000-0000-0000-000000000003"),
            uuid.UUID("00000000-0000-0000-0000-000000000001"),
            uuid.UUID("00000000-0000-0000-0000-000000000002"),
        ]
        for submission_id in ids:
            self._insert_submission("101", submitted_at=submitted_at, submission_id=submission_id)

        first = self.client.get("/coach_api/coach/marking-queue?page=1&page_size=1")
        second = self.client.get("/coach_api/coach/marking-queue?page=2&page_size=1")
        bounded = self.client.get("/coach_api/coach/marking-queue?page_size=1000000")

        self.assertEqual(first.json()["items"][0]["id"], str(sorted(ids)[0]))
        self.assertEqual(second.json()["items"][0]["id"], str(sorted(ids)[1]))
        self.assertEqual(first.json()["pagination"]["totalPages"], 3)
        self.assertEqual(bounded.json()["pagination"]["pageSize"], 100)

    def test_status_date_filters_and_summary_are_database_aggregated(self):
        now = timezone.now()
        pending_id = self._insert_submission("101", submitted_at=now - timedelta(days=10))
        self._insert_submission("101", status="accepted", submitted_at=now - timedelta(days=2))
        self._insert_submission("102", status="referred", submitted_at=now - timedelta(days=1))
        self._insert_submission("999", status="accepted", submitted_at=now)

        response = self.client.get(
            "/coach_api/coach/marking-queue",
            {
                "status": "pending",
                "date_from": (now - timedelta(days=20)).date().isoformat(),
                "date_to": now.date().isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual([item["id"] for item in body["items"]], [str(pending_id)])
        self.assertEqual(body["summary"]["totalItems"], 3)
        self.assertEqual(body["summary"]["activeLearners"], 2)
        self.assertEqual(body["summary"]["pendingItems"], 1)
        self.assertEqual(body["summary"]["acceptedItems"], 1)
        self.assertEqual(body["summary"]["referredItems"], 1)
        self.assertEqual(body["summary"]["overdueItems"], 1)

    @patch("coach_api.views.LearnerProfile.objects.annotate")
    def test_empty_caseload_does_not_query_reflection_table(self, annotate):
        annotate.return_value.filter.return_value.values_list.return_value = []

        with CaptureQueriesContext(connections["enrolment"]) as captured:
            response = self.client.get("/coach_api/coach/marking-queue")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"], [])
        reflection_queries = [
            query["sql"] for query in captured.captured_queries
            if "learning_reflection_submissions" in query["sql"]
        ]
        self.assertEqual(reflection_queries, [])
        self.assertFalse(connections["enrolment"].in_atomic_block)
        self.assertTrue(LoginAccount.objects.filter(pk=self.account.pk).exists())
        again = self.client.get("/coach_api/coach/marking-queue")
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()["items"], [])

    def test_owned_submission_can_be_loaded_directly(self):
        submission_id = self._insert_submission("101")

        response = self.client.get(f"/coach_api/coach/marking-queue/{submission_id}")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["item"]["id"], str(submission_id))

    def test_canonical_profile_fk_and_enrolment_projection_for_both_kinds(self):
        for kind in ("apprenticeship", "commercial"):
            with self.subTest(kind=kind):
                source, profile = self._learner(kind, kind=kind)
                submission_id = self._insert_submission(kind)
                self.assertNotEqual(source.pk, profile.pk)
                response = self.client.get(f"/coach_api/coach/marking-queue/{submission_id}")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(str(response.json()["item"]["learnerId"]), str(source.pk))
                with connections['enrolment'].cursor() as cursor:
                    cursor.execute('''SELECT learner_id, legacy_enrolment_id, pg_typeof(learner_id)::text
                        FROM "Learner".learning_reflection_submissions WHERE id=%s''', [submission_id])
                    self.assertEqual(cursor.fetchone(), (profile.pk, str(source.pk), 'bigint'))
                # The disposable fixture must enforce actual profile ownership,
                # not merely accept numeric identifiers with no parent record.
                with self.assertRaises(IntegrityError), transaction.atomic(using='enrolment'):
                    with connections['enrolment'].cursor() as cursor:
                        cursor.execute('''UPDATE "Learner".learning_reflection_submissions
                            SET learner_id=-1 WHERE id=%s''', [submission_id])

    def test_learner_drafts_are_not_in_the_marking_queue(self):
        now = timezone.now()
        pending_id = self._insert_submission("101", submitted_at=now - timedelta(days=1))
        draft_id = self._insert_submission("101", status="draft", submitted_at=now - timedelta(days=10))

        listed = self.client.get("/coach_api/coach/marking-queue", {"status": "all"})
        loaded = self.client.get(f"/coach_api/coach/marking-queue/{draft_id}")
        decided = self.client.patch(
            f"/coach_api/coach/marking-queue/{draft_id}",
            data=json.dumps({"decision": "accepted"}),
            content_type="application/json",
        )

        self.assertEqual(listed.status_code, 200)
        body = listed.json()
        self.assertEqual([item["id"] for item in body["items"]], [str(pending_id)])
        self.assertEqual(body["pagination"]["totalItems"], 1)
        self.assertEqual(body["summary"]["totalItems"], 1)
        self.assertEqual(body["summary"]["pendingItems"], 1)
        self.assertEqual(body["summary"]["overdueItems"], 0)
        self.assertEqual(body["summary"]["reflectionItems"], 1)
        self.assertEqual(loaded.status_code, 404)
        self.assertEqual(decided.status_code, 404)
        with connections["enrolment"].cursor() as cursor:
            cursor.execute(
                'select status from "Learner".learning_reflection_submissions where id = %s',
                [draft_id],
            )
            self.assertEqual(cursor.fetchone()[0], "draft")

    @patch("coach_api.views.LearnerProfile.objects.annotate")
    def test_missing_schema_fails_safely_without_repair(self, annotate):
        annotate.return_value.filter.return_value.values_list.return_value = [101]
        cursor = MagicMock()
        cursor.execute.side_effect = DatabaseError(
            'relation "Learner.learning_reflection_submissions" does not exist'
        )
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor

        with patch("coach_api.views.connections", {"enrolment": connection}):
            with self.assertLogs("coach_api.views", level="ERROR"):
                response = self.client.get("/coach_api/coach/marking-queue")

        self.assertEqual(response.status_code, 502)
        body = response.json()
        self.assertEqual(body["error"], "marking_queue_unavailable")
        self.assertEqual(body["message"], "Could not load the marking queue.")
        self.assertTrue(body["request_id"])
        self.assertNotIn("relation", response.content.decode().lower())
        attempted_sql = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertTrue(attempted_sql)
        self.assertFalse(any(DDL_PATTERN.search(sql) for sql in attempted_sql))
