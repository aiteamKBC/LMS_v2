"""Exercise import commits and rollbacks against isolated in-memory SQLite.

Run with --settings=config.settings_sqlite_test. This suite owns its connection
and creates only temporary model tables; it never opens a configured database.
"""
import json
from contextlib import ExitStack
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connections
from django.db.utils import ConnectionHandler
from django.test import RequestFactory
from openpyxl import Workbook

from login.models import LoginAccount
from . import learner_import
from .models import (EnrolmentUser, LearnerProfile, PlacementProgramme,
                     PlacementCohort, PlacementGroup, PlacementCoach)
from .tests_learner_import import bookable_day, references


@skipUnless(getattr(settings, "USE_SQLITE_FOR_TESTS", False), "Requires isolated SQLite test settings.")
class LearnerImportTransactionTests(TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        config = {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}
        handler = ConnectionHandler({"default": dict(config), "enrolment": dict(config)})
        self.database = handler["enrolment"]
        self.stack.callback(self.database.close)
        self.stack.enter_context(patch.object(connections._connections, "enrolment", self.database, create=True))
        self.stack.enter_context(patch.object(connections._connections, "default", self.database, create=True))
        for model, table in ((EnrolmentUser, "import_students"),
                             (LoginAccount, "import_accounts"),
                             (LearnerProfile, "import_profiles"),
                             (PlacementProgramme, "import_programmes"),
                             (PlacementCohort, "import_cohorts"),
                             (PlacementGroup, "import_groups"),
                             (PlacementCoach, "import_coaches")):
            self.stack.enter_context(patch.object(model._meta, "db_table", table))
        with self.database.schema_editor() as editor:
            for model in (PlacementProgramme, PlacementCohort, PlacementGroup, PlacementCoach):
                editor.create_model(model)
            editor.create_model(EnrolmentUser)
            editor.create_model(LoginAccount)
        PlacementProgramme.objects.using('enrolment').create(programme_id='p1', name='Business')
        # The private profile fixture includes the current concrete columns so date
        # writes and their signal readers can use the real model.
        with self.database.cursor() as cursor:
            columns = [f'{self.database.ops.quote_name(field.column)} {field.db_type(self.database)}'
                       for field in LearnerProfile._meta.concrete_fields]
            cursor.execute('CREATE TABLE import_profiles (' + ', '.join(columns) + ')')
            cursor.execute('CREATE UNIQUE INDEX import_account_email ON import_accounts ("Subject_type", lower("Email"))')
        self.stack.enter_context(patch('learner_api.learner_dates.learner_profile_for_source',
            side_effect=lambda source: LearnerProfile._base_manager.only(
                'id', 'learner_start_date', 'learner_end_date', 'updated_at'
            ).filter(enrolment_id=source.pk).first()))
        self.actor = SimpleNamespace(role="staff", email="officer@example.test", is_active=True)
        self.stack.enter_context(patch("login.permissions.authenticate_request", return_value=self.actor))
        self.stack.enter_context(patch.dict("os.environ", {"LEARNER_API_REQUIRE_AUTH": "1"}))
        self.stack.enter_context(patch.object(learner_import, "load_references", side_effect=references))
        # The transaction under test includes learner/account writes. Model the
        # canonical profile synchronizer with a real write on that same private
        # connection, without invoking curriculum provisioning. Progression
        # still runs against an explicitly empty canonical plan fixture.
        def sync_profile(learner):
            profile_id = 1000 + learner.pk
            with self.database.cursor() as cursor:
                cursor.execute('INSERT INTO import_profiles (id,enrolment_id,email) VALUES (%s,%s,%s)', [profile_id, learner.pk, learner.email])
            learner._educational_placement = SimpleNamespace(
                pk=profile_id, programme_id='p1', cohort_id=None, group_id=None,
                programme_record=SimpleNamespace(name='Business'), cohort_record=None, group_record=None)
            learner._directory_has_learning_plan = False
        self.stack.enter_context(patch('learner_api.views.sync_active_user', side_effect=sync_profile))
        plans = self.stack.enter_context(patch('learner_api.models.LearnerTrainingPlanModule.objects'))
        plans.using.return_value.filter.return_value.exists.return_value = False
        self.stack.enter_context(patch('learner_api.views.case_owner_coach', return_value={
            'coach_name': 'Test Coach', 'coach_email': 'coach@example.test'}))
        self.stack.enter_context(patch('learner_api.views.book_first_session', return_value={'status': 'scheduled'}))
        self.send_email = self.stack.enter_context(patch("login.services.send_invitation"))

    def upload(self, *, dry_run=False, date_only=False):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Students"
        sheet.append(["First name", "Surname", "Email", "Programme ID", "Case owner", "First session date", "First session time"])
        sheet.append(["First", "Learner", "first@example.test", "p1", "Test Coach", bookable_day(), None if date_only else '09:00'])
        sheet.append(["Second", "Learner", "second@example.test", "p1", "Test Coach", bookable_day(), None if date_only else '09:00'])
        content = BytesIO()
        workbook.save(content)
        workbook.close()
        request = RequestFactory().post(
            "/learner_api/enrolment-users/import/",
            {"file": SimpleUploadedFile("students.xlsx", content.getvalue()),
             "dryRun": str(dry_run).lower()},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        request.login_account = self.actor
        response = learner_import.import_students(request)
        return response.status_code, json.loads(response.content)

    def test_preview_does_not_create_students_or_accounts(self):
        status, body = self.upload(dry_run=True)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["count"], 2)
        self.assertEqual(body["imported"], 0)
        self.assertEqual(EnrolmentUser.all_learners.count(), 0)
        self.assertEqual(LoginAccount.objects.count(), 0)
        self.send_email.assert_not_called()

    def test_commit_creates_linked_commercial_learners_without_email(self):
        status, body = self.upload()
        self.assertEqual(status, 201, body)
        self.assertEqual(body["imported"], 2)
        learners = list(EnrolmentUser.all_learners.order_by("email"))
        self.assertEqual(len(learners), 2)
        self.assertNotEqual(learners[0].uuid, learners[1].uuid)
        for learner in learners:
            self.assertEqual(learner.learner_type, "commercial")
            self.assertEqual(learner.programme_status, "Delivery")
            self.assertEqual(learner.status, "FullUser")
            self.assertEqual(learner.type, "User")
            self.assertTrue(learner.invite_to_platform)
            account = LoginAccount.objects.get(subject_type="learner", subject_id=learner.pk)
            self.assertEqual(account.email, learner.email)
            self.assertEqual(account.role, "learner")
            self.assertEqual(account.password_hash, "")
        self.assertTrue(all(row["invitation"]["awaitingInvitation"] for row in body["results"]))
        self.send_email.assert_not_called()

    def test_second_account_database_failure_rolls_back_entire_batch(self):
        existing = EnrolmentUser.all_learners.create(username="Existing", email="existing@example.test", programme_id='p1')
        with self.database.cursor() as cursor:
            cursor.execute('''CREATE TRIGGER reject_second_account
                BEFORE INSERT ON import_accounts
                WHEN NEW."Email" = 'second@example.test'
                BEGIN SELECT RAISE(ABORT, 'Injected account failure'); END''')
        with self.assertLogs("login", level="ERROR"):
            status, body = self.upload()
        self.assertEqual(status, 400, body)
        self.assertEqual(body["imported"], 0)
        self.assertEqual(list(EnrolmentUser.all_learners.values_list("pk", flat=True)), [existing.pk])
        self.assertEqual(LoginAccount.objects.count(), 0)
        with self.database.cursor() as cursor:
            cursor.execute('SELECT count(*) FROM import_profiles')
            self.assertEqual(cursor.fetchone()[0], 0)
        self.assertFalse(self.database.in_atomic_block)
        self.send_email.assert_not_called()

    def test_reupload_rejects_duplicates_without_creating_extra_rows(self):
        self.assertEqual(self.upload()[0], 201)
        status, body = self.upload()
        self.assertEqual(status, 400, body)
        self.assertEqual(body["imported"], 0)
        self.assertEqual(len(body["errors"]), 2)
        self.assertEqual(EnrolmentUser.all_learners.count(), 2)
        self.assertEqual(LoginAccount.objects.count(), 2)
        self.send_email.assert_not_called()

    def test_date_only_import_records_start_date_without_an_unhandled_error(self):
        status, body = self.upload(date_only=True)
        self.assertEqual(status, 201, body)
        expected = bookable_day()
        for source in EnrolmentUser.all_learners.all():
            self.assertEqual(str(source.learner_start_date), str(expected))
            profile = LearnerProfile._base_manager.only('id', 'learner_start_date').get(enrolment_id=source.pk)
            self.assertEqual(profile.learner_start_date, source.learner_start_date)
        self.assertEqual(body['imported'], 2)
        self.assertEqual(EnrolmentUser.all_learners.count(), 2)
        self.send_email.assert_not_called()
