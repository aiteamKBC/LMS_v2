"""No-DB tests: only an administrator may grant access when creating staff.

The refusal must come before the Staff_users row is written, so a staff member
cannot leave a granted row behind for a later invitation to activate.
"""
import inspect
import json
from types import SimpleNamespace
from unittest import TestCase, mock

from django.test import RequestFactory

from learner_api import views

staff_users = inspect.unwrap(views.staff_users)


def post(body, role):
    request = RequestFactory().post(
        "/learner_api/staff-users/", data=json.dumps(body), content_type="application/json"
    )
    request.login_account = SimpleNamespace(role=role, is_active=True,
                                            subject_type="staff", subject_id=1)
    return request


BODY = {"username": "Ada Lovelace", "email": "ada@kbc.test", "position": "Admin"}


class StaffCreateSuperAdminTests(TestCase):
    def run_view(self, body, role):
        created = SimpleNamespace(id=9, pk=9)
        with mock.patch.object(views.StaffUser.objects, "create", return_value=created) as create, \
                mock.patch.object(views, "to_staff_row", return_value={"id": 9}), \
                mock.patch.object(views, "_send_platform_invitation", return_value={}), \
                mock.patch.object(views, "ensure_staff_curriculum_profiles", return_value={}):
            response = staff_users(post(body, role))
        return response, create

    def test_staff_cannot_create_super_admin(self):
        response, create = self.run_view({**BODY, "access": "super-admin"}, "staff")
        self.assertEqual(response.status_code, 403)
        create.assert_not_called()

    def test_staff_cannot_create_super_admin_through_accesses(self):
        response, create = self.run_view({**BODY, "accesses": ["coach", "super-admin"]}, "staff")
        self.assertEqual(response.status_code, 403)
        create.assert_not_called()

    def test_admin_can_create_super_admin(self):
        response, create = self.run_view({**BODY, "access": "super-admin"}, "admin")
        self.assertEqual(response.status_code, 201)
        create.assert_called_once()

    def test_staff_cannot_grant_any_other_access(self):
        for access in ("tutor", "coach", "curriculum", "enrolment", "integrations"):
            with self.subTest(access=access):
                response, create = self.run_view({**BODY, "access": access}, "staff")
                self.assertEqual(response.status_code, 403)
                create.assert_not_called()

    def test_admin_can_create_a_tutor(self):
        response, create = self.run_view({**BODY, "access": "tutor"}, "admin")
        self.assertEqual(response.status_code, 201)
        create.assert_called_once()

    def test_staff_can_still_create_without_access(self):
        response, create = self.run_view(BODY, "staff")
        self.assertEqual(response.status_code, 201)
        create.assert_called_once()


class StaffPatchAccessExtraTests(TestCase):
    def test_staff_cannot_clear_extra_accesses(self):
        # `accesses: []` with no primary writes only Access_extra; it is still
        # an access change and must need an administrator.
        target = SimpleNamespace(pk=5, access="coach", access_extra="tutor")
        request = RequestFactory().patch(
            "/learner_api/staff-users/5/", data=json.dumps({"accesses": []}),
            content_type="application/json")
        request.login_account = SimpleNamespace(role="staff", is_active=True,
                                                subject_type="staff", subject_id=1)
        detail = inspect.unwrap(views.staff_user_detail)
        with mock.patch("login.workspace_grants.with_coach_grants",
                        return_value=SimpleNamespace(get=lambda **kwargs: target)):
            response = detail(request, 5)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(target.access_extra, "tutor")
