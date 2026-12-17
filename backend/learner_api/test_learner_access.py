"""Exercise login changes on private in-memory tables with synthetic identities."""
import json
from datetime import timedelta
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from django.db import DatabaseError, connections
from django.db.utils import ConnectionHandler
from django.test import RequestFactory
from django.utils import timezone

from login import identity, invitations, platform_admin, services, sessions
from login.models import Invitation, LoginAccount, LoginAudit, LoginSession
from login.security import hash_token
from .learner_access import change_learner_access
from .views import _annotate_account_state, enrolment_users


class LearnerAccessTests(TestCase):
    def setUp(self):
        # These unmanaged schemas are absent from Django's SQLite test runner.
        # Never create tables on the configured database, even in a test process.
        config = {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}
        db = ConnectionHandler({"default": dict(config), "enrolment": dict(config)})["enrolment"]
        self.addCleanup(connections.__setitem__, "enrolment", connections["enrolment"])
        connections["enrolment"] = db
        self.enterContext(patch("config.cache_versions.bump"))
        self.enterContext(patch("login.session_cache.enabled", return_value=False))
        self.enterContext(patch("socket.socket", side_effect=AssertionError("Network forbidden")))
        db.ensure_connection()
        self.addCleanup(db.connection.close)
        # SQLite RETURNING rejects schema-qualified names. Use lastrowid.
        db.features.can_return_columns_from_insert = False
        self.sql = db.connection.execute
        self.sql("ATTACH DATABASE ':memory:' AS login")
        self.sql("ATTACH DATABASE ':memory:' AS enrolment")
        self.sql("ATTACH DATABASE ':memory:' AS curriculum")
        self.sql("CREATE TABLE curriculum.coaches (staff_user_id INTEGER, id TEXT, name TEXT, email TEXT, "
                 "staff_uuid TEXT, staff_status TEXT, directory_visible BOOLEAN, coach_access_enabled BOOLEAN)")
        self.sql("INSERT INTO curriculum.coaches VALUES (2,'c2','Coach','coach@example.invalid',NULL,'active',1,1)")
        self.sql('CREATE TABLE enrolment."Staff_users" (id INTEGER PRIMARY KEY, Access TEXT, Access_extra TEXT)')
        self.sql("INSERT INTO enrolment.Staff_users VALUES (1,'coach','enrolment'),(2,'coach',''),(3,'super-admin','')")
        self.sql('CREATE TABLE enrolment."Created_users" (id INTEGER PRIMARY KEY, Email TEXT, " Status" TEXT, '
                 'Learner_type TEXT, Programme_status TEXT, Username TEXT, programme_id TEXT)')
        # SQLite cannot create cross-schema references. Use the actual columns
        # while leaving those constraints to PostgreSQL.
        with db.schema_editor() as editor:
            for model in (LoginAccount, LoginSession, LoginAudit, Invitation):
                columns = []
                for field in model._meta.local_fields:
                    definition, _ = editor.column_sql(model, field)
                    columns.append(f'"{field.column}" {definition}')
                self.sql(f'CREATE TABLE "{model._meta.db_table}" ({", ".join(columns)})')
        self.factory = RequestFactory()
        self.officer = LoginAccount(pk=91, role="staff", subject_type="staff", subject_id=1,
                                    email="officer@example.invalid")
        self.admin = LoginAccount(pk=92, role="admin", subject_type="staff", subject_id=3,
                                  email="admin@example.invalid")
        for pk, kind in [(11, "commercial"), (12, "apprenticeship")]:
            email = f"learner{pk}@example.invalid"
            self.sql("INSERT INTO enrolment.Created_users VALUES (?,?,'FullUser',?,'Active','Example','Course')",
                     (pk, email, kind))
            account = LoginAccount.objects.create(
                pk=100 + pk, subject_type="learner", subject_id=pk, role="learner", email=email,
                password_hash="synthetic", password_set_at=timezone.now(), failed_attempts=2,
            )
            LoginSession.objects.create(account=account, token_hash=hash_token(str(pk)),
                                        expires_at=timezone.now() + timedelta(hours=1))

    def change(self, pk=11, *, action="suspend", reason="payment", actor=None, header=True):
        request = self.factory.post("/", data={"action": action, "reason": reason},
                                    content_type="application/json")
        if header:
            request.META["HTTP_X_REQUESTED_WITH"] = "XMLHttpRequest"
        request.login_account = self.officer if actor is None else actor
        return change_learner_access(request, pk)

    def test_round_trip_is_scoped_and_preserves_enrolment_credentials_and_history(self):
        before = self.sql("SELECT * FROM enrolment.Created_users ORDER BY id").fetchall()
        for pk, other in [(11, 12), (12, 11)]:
            with self.subTest(learner=pk):
                account = LoginAccount.objects.get(subject_id=pk)
                self.assertIsNotNone(sessions.resolve_session(str(pk)))
                self.assertEqual(self.change(pk).status_code, 200)
                self.assertIsNone(identity.account_for_email(account.email))
                self.assertIsNone(sessions.resolve_session(str(pk)))
                self.assertTrue(LoginAccount.objects.get(subject_id=other).is_active)
                if pk == 11:
                    self.assertIsNotNone(sessions.resolve_session(str(other)))
                self.assertEqual(self.change(pk).status_code, 409)
                audit = LoginAudit.objects.get(account_id=account.pk)
                self.assertIn("Payment outstanding", audit.reason)
                self.assertIn(self.officer.email, audit.reason)
                self.assertEqual(self.change(pk, action="restore").status_code, 200)
                restored = identity.account_for_email(account.email)
                self.assertEqual(restored.pk, account.pk)
                self.assertEqual((restored.password_hash, restored.failed_attempts), ("synthetic", 2))
                self.assertIsNone(sessions.resolve_session(str(pk)))
                self.assertEqual(LoginAudit.objects.filter(account_id=account.pk, event="enrolment_restore").count(), 1)
        self.assertEqual(before, self.sql("SELECT * FROM enrolment.Created_users ORDER BY id").fetchall())

    def test_requires_a_live_staff_grant_and_request_header(self):
        self.assertEqual(change_learner_access(self.factory.post("/"), 11).status_code, 401)
        for role in ("learner", "employer", "staff"):
            actor = LoginAccount(role=role, subject_type=role, subject_id=2)
            self.assertEqual(self.change(actor=actor).status_code, 403)
        self.assertEqual(self.change(header=False).status_code, 403)
        self.assertEqual(self.change(action="delete").status_code, 400)
        self.assertEqual(self.change(reason="").status_code, 400)
        self.assertFalse(LoginAudit.objects.exists())
        self.assertEqual(self.change(actor=self.admin).status_code, 200)

    def test_never_targets_a_shared_staff_login_an_archive_or_a_missing_user(self):
        self.assertEqual(self.change(999).status_code, 404)
        self.sql("""UPDATE enrolment.Created_users SET " Status"='Archived' WHERE id=12""")
        self.assertEqual(self.change(12).status_code, 409)
        account = LoginAccount.objects.get(subject_id=11)
        LoginAccount.objects.create(subject_type="staff", subject_id=11, email=account.email, role="staff")
        self.assertEqual(self.change().status_code, 409)
        self.sql("UPDATE login.Login_accounts SET Subject_id=99 WHERE id=111")
        self.assertEqual(self.change().status_code, 404)
        self.assertFalse(LoginAccount.objects.filter(is_active=False).exists())

    def test_audit_or_session_failure_rolls_back_every_change(self):
        for target in ("login.models.LoginAudit.objects.create", "learner_api.learner_access.revoke_all_for_account"):
            with patch(target, side_effect=DatabaseError("synthetic")):
                self.assertEqual(self.change().status_code, 503)
            self.assertIsNotNone(sessions.resolve_session("11"))
            self.assertFalse(LoginAudit.objects.exists())

    def test_directory_distinguishes_password_setup_and_suspension_and_limits_disclosure(self):
        self.assertEqual(self.change().status_code, 200)
        rows = [{"id": "11"}, {"id": "12"}, {"id": "13"}]
        _annotate_account_state(rows, "learner")
        self.assertNotIn("lmsAccess", rows[0])
        self.assertTrue(rows[0]["hasSignedIn"])
        _annotate_account_state(rows, "learner", show_access=True)
        self.assertEqual([row.get("lmsAccess") for row in rows], ["suspended", "enabled", None])
        self.assertFalse(rows[2]["hasAccount"])

    def test_directory_limits_access_controls_to_primary_or_extra_enrolment_and_admin_grants(self):
        for grant, extra, allowed in [
            ("enrolment", "", True), ("coach", "enrolment", True),
            ("super-admin", "", True), ("coach", "", False), ("", "", False),
        ]:
            with self.subTest(grant=grant, extra=extra):
                request = self.factory.get("/learner_api/enrolment-users/")
                request.login_account = self.admin if grant == "super-admin" else self.officer
                request.login_staff_subject = SimpleNamespace(access=grant, access_extra=extra)
                with patch("learner_api.views.learner_directory_queryset", return_value=[11]), \
                        patch("learner_api.views.with_placements", side_effect=list), \
                        patch("learner_api.views.to_directory_row", return_value={"id": "11"}):
                    response = enrolment_users(request)
                row = json.loads(response.content)["results"][0]
                self.assertEqual(row.get("lmsAccess"), "enabled" if allowed else None)
                self.assertNotIn("reason", row)

    def test_officer_and_admin_can_each_restore_an_existing_learner_suspension(self):
        self.sql("UPDATE login.Login_accounts SET Is_active=0 WHERE id=111")
        LoginAudit.objects.create(event="admin_suspend", account_id=111, succeeded=True)
        rows = [{"id": "11"}]
        _annotate_account_state(rows, "learner", show_access=True)
        self.assertEqual(rows[0]["lmsAccess"], "suspended")
        self.assertEqual(self.change(action="restore").status_code, 200)
        self.assertIsNone(sessions.resolve_session("11"))
        self.assertEqual(self.change().status_code, 200)
        self.assertEqual(self.change(action="restore", actor=self.admin).status_code, 200)
        self.assertTrue(LoginAccount.objects.get(pk=111).is_active)

    def test_invitation_cannot_reactivate_or_reinvite_a_suspended_learner(self):
        account = LoginAccount.objects.get(pk=111)
        account.password_hash = ""
        account.password_set_at = None
        account.save()
        _, token = invitations.create_invitation(account)
        self.assertEqual(invitations.peek_invitation(token)["role"], "learner")
        self.assertEqual(self.change().status_code, 200)
        with self.assertRaises(invitations.TokenError):
            invitations.peek_invitation(token)
        with self.assertRaises(invitations.TokenError):
            invitations.accept_invitation(token, "unused")
        account.refresh_from_db()
        self.assertFalse(account.is_active)
        subject = SimpleNamespace(username="Example", email=account.email)
        with patch("login.services.send_invitation") as mail:
            outcome = services.invite_subject("learner", 11, subject=subject, inviter=self.officer)
            self.assertFalse(outcome["invited"])
            mail.assert_not_called()
        request = self.factory.post("/", data={"action": "resend-invitation"}, content_type="application/json",
                                    HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        request.login_account = self.admin
        self.assertEqual(platform_admin.account_action(request, account.pk).status_code, 409)
        self.assertEqual(self.change(action="restore").status_code, 200)
        self.assertEqual(invitations.peek_invitation(token)["role"], "learner")
        with patch.object(invitations, "validate_password_strength"), \
                patch.object(invitations, "hash_password", return_value="synthetic-new"):
            invitations.accept_invitation(token, "synthetic")
        self.assertTrue(LoginAccount.objects.get(pk=111).has_password)
        with self.assertRaises(invitations.TokenError):
            invitations.peek_invitation(token)
