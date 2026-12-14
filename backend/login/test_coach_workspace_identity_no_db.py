"""Coach grant source, shared multi-workspace access and impersonation limits."""
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch
from django.db import DatabaseError
from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase
from coach_api import auth
from coach_api.identities import CoachIdentity
from login import permissions, workspace_grants
from login.identity import account_payload


class CoachGrantSourceTests(SimpleTestCase):
    def setUp(self):
        self.coach = CoachIdentity(17,'coach-a','Canonical Coach','coach@example.invalid','uuid-a','FullUser',True)
        self.staff = SimpleNamespace(pk=17,id=17,access='coach',access_extra='tutor',position='Admin')

    def test_stale_staff_coach_grant_does_not_keep_revoked_access(self):
        with patch('coach_api.identities.coach_for_staff', return_value=None) as lookup:
            self.assertEqual(workspace_grants.staff_accesses(self.staff), {'tutor'})
        lookup.assert_called_once_with(17)

    def test_coach_table_grant_combines_with_unchanged_other_workspaces(self):
        self.staff.access='tutor'; self.staff.access_extra='record-monitor'
        with patch('coach_api.identities.coach_for_staff', return_value=self.coach):
            self.assertEqual(workspace_grants.staff_accesses(self.staff), {'coach','tutor','record-monitor'})

    def test_super_admin_stays_a_shared_override_without_inventing_a_coach(self):
        self.staff.access='super-admin'
        with patch('coach_api.identities.coach_for_staff') as lookup:
            self.assertEqual(workspace_grants.staff_accesses(self.staff), {'super-admin'})
        lookup.assert_not_called()

    def test_authenticated_request_reuses_only_its_fresh_grants(self):
        account=SimpleNamespace(subject_type='staff',_staff_accesses=frozenset({'coach','tutor'}))
        with patch('learner_api.models.StaffUser.objects') as rows:
            self.assertEqual(permissions._accesses_of(account), {'coach','tutor'})
            account._staff_access_unavailable=True
            self.assertEqual(permissions._accesses_of(account), set())
        rows.filter.assert_not_called()

    def test_actor_uses_coach_profile_and_stable_account_id_without_staff_reads(self):
        account=SimpleNamespace(subject_type='staff',subject_id=17,_staff_accesses=frozenset({'coach','tutor'}))
        with patch('coach_api.identities.coach_for_staff', return_value=self.coach), patch('learner_api.models.StaffUser.objects') as rows:
            actor=workspace_grants.staff_actor(account)
        self.assertEqual((actor.id,actor.username,actor.email),(17,'Canonical Coach','coach@example.invalid'))
        self.assertEqual(actor.access_extra,'tutor')
        rows.filter.assert_not_called()

    def test_unreadable_coach_grant_fails_closed(self):
        account=SimpleNamespace(subject_type='staff',subject_id=17)
        with patch('learner_api.models.StaffUser.objects') as rows, patch('coach_api.identities.coach_for_staff',side_effect=DatabaseError('unavailable')):
            rows.filter.return_value.only.return_value.first.return_value=self.staff
            self.assertEqual(permissions._accesses_of(account),set())

    def test_staff_list_projects_grants_in_one_query_and_does_not_read_each_coach(self):
        from learner_api.models import StaffUser
        query=workspace_grants.with_coach_grants(StaffUser.objects.filter(pk__in=[17,18])).only('id','access','access_extra')
        sql,params=query.query.get_compiler(using='enrolment').as_sql()
        with sqlite3.connect(':memory:') as db:
            db.executescript('''ATTACH DATABASE ':memory:' AS enrolment;
                ATTACH DATABASE ':memory:' AS curriculum;
                CREATE TABLE enrolment.Staff_users(id integer,Access text,Access_extra text);
                CREATE TABLE curriculum.coaches(id text,staff_user_id integer,coach_access_enabled boolean);
                INSERT INTO enrolment.Staff_users VALUES(17,'coach','tutor'),(18,'tutor','coach');
                INSERT INTO curriculum.coaches VALUES('a',17,0),('b',18,1);''')
            rows=db.execute(sql.replace('%s','?'),params).fetchall()
        with patch('coach_api.identities.coach_for_staff') as lookup:
            actual={row[0]:workspace_grants.staff_accesses(SimpleNamespace(
                pk=row[0],access=row[1],access_extra=row[2],_coach_access_enabled=bool(row[3]))) for row in rows}
        self.assertEqual(actual,{17:{'tutor'},18:{'tutor','coach'}})
        lookup.assert_not_called()

    def test_me_payload_removes_revoked_coach_workspace_and_landing_page(self):
        account=SimpleNamespace(id=1,subject_type='staff',subject_id=17,role='staff',email=self.coach.email,
            display_name='Canonical Coach',has_password=True,last_login_at=None)
        with patch('coach_api.identities.coach_for_staff',return_value=None), patch('login.learner_enrolment.existing_learner_record',return_value=None):
            payload=account_payload(account,subject=self.staff)
        self.assertEqual(payload['accesses'],['tutor'])
        self.assertEqual(payload['access'],'')


class CoachIdentityGuardTests(SimpleTestCase):
    def setUp(self):
        self.account=SimpleNamespace(subject_type='staff',subject_id=17,role='staff',_staff_accesses=frozenset({'coach'}))
        self.coach=CoachIdentity(17,'coach-a','Canonical Coach','coach@example.invalid','uuid-a','FullUser',True)
        self.factory=RequestFactory()

    def call(self,query=None,method='get',grants=None,missing=False):
        if grants is not None:
            self.account._staff_accesses=frozenset(grants)
        def authenticated(request):
            request.login_account=self.account
            return self.account
        view=auth.coach_access_required(lambda request:JsonResponse({'email':request.coach_email,'id':request.coach_staff.id}))
        with patch('login.permissions.authenticate_request',side_effect=authenticated), \
                patch('coach_api.identities.coach_for_staff',return_value=None if missing else self.coach), \
                patch('coach_api.auth._find_coach_staff',return_value=None if missing else self.coach), \
                patch('coach_api.auth._find_canonical_coach',return_value=None if missing else
                      SimpleNamespace(pk=self.coach.coach_id,email=self.coach.email)) as canonical, \
                patch('learner_api.models.StaffUser.objects') as rows:
            rows.filter.return_value.only.return_value.first.return_value=SimpleNamespace(id=99,email='admin@example.invalid',username='Admin')
            response=view(getattr(self.factory,method)('/coach_api/coach/dashboard',query or {}))
        if canonical.called:
            canonical.assert_called_once_with(self.coach.email)
        return response

    def test_own_coach_uses_canonical_profile(self):
        response=self.call()
        self.assertEqual(response.status_code,200)
        self.assertEqual(json.loads(response.content),{'email':self.coach.email,'id':17})

    def test_secondary_coach_grant_can_open_own_workspace(self):
        self.assertEqual(self.call(grants={'coach','tutor'}).status_code,200)

    def test_other_owner_and_other_view_as_are_rejected(self):
        for key in ('ownerEmail','viewAsCoach'):
            self.assertEqual(self.call({key:'other@example.invalid'}).status_code,403)

    def test_missing_or_revoked_profile_is_not_granted_by_cached_role(self):
        self.assertEqual(self.call(missing=True).status_code,403)
        self.assertEqual(self.call(grants={'tutor'}).status_code,403)

    def test_admin_requires_selection_and_cannot_write_as_the_coach(self):
        self.assertEqual(self.call(grants={'super-admin'}).status_code,403)
        self.assertEqual(self.call({'viewAsCoach':self.coach.email},grants={'super-admin'}).status_code,200)
        # Query string is used because JSON/form payloads are deliberately distinct.
        self.assertEqual(self.call({'viewAsCoach':self.coach.email},method='post',grants={'super-admin'}).status_code,403)

    def test_learner_and_employer_sessions_remain_forbidden(self):
        for kind in ('learner','employer'):
            self.account.role=kind;self.account.subject_type=kind
            self.assertEqual(self.call().status_code,403)
