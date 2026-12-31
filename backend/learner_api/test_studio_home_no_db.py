"""Studio-only projection boundaries; default Weekly consumers stay unchanged."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase
from django.db import DatabaseError
from . import dashboard_weekly as weekly


class StudioHomeBoundaryTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_same_authorization_for_each_learner_type_and_staff_preview(self):
        for kind in ('commercial','apprenticeship'):
            for role,subject,status in ((None,None,401),('learner',266,404),('employer',265,403),
                    ('learner',265,200),('staff',9,200),('admin',9,200)):
                with self.subTest(kind=kind,role=role,subject=subject):
                    cache.clear()
                    account = SimpleNamespace(id=1,role=role,subject_id=subject) if role else None
                    model = MagicMock()
                    model.DoesNotExist = type('Missing',(Exception,),{})
                    request = RequestFactory().get(f'/learner_api/studio/{kind}/265/home/')
                    request.login_account = account
                    with patch('login.permissions.authenticate_request',return_value=account), \
                         patch.dict(weekly.SOURCE_MODELS,{kind:model}), \
                         patch.object(weekly,'read_dashboard_weekly',return_value={'modules':[],'weeks':[],'selectedWeek':None}) as read:
                        response = weekly.dashboard_weekly(request,kind=kind,pk=265,home_projection=True)
                    self.assertEqual(response.status_code,status)
                    if status == 200:
                        self.assertTrue(read.call_args.kwargs['home_projection'])
                        self.assertTrue(read.call_args.kwargs['module_navigation'])
                        self.assertTrue(read.call_args.kwargs['prefer_current'])
                        self.assertEqual(response['Cache-Control'],'private, no-store')
                    else:
                        read.assert_not_called()

    def test_legacy_url_query_cannot_enable_home_projection(self):
        account = SimpleNamespace(id=1,role='learner',subject_id=265)
        request = RequestFactory().get('/learner_api/dashboard/commercial/265/weekly/plan/?home_projection=true&navigation=module')
        request.login_account = account
        model = MagicMock()
        model.DoesNotExist = type('Missing',(Exception,),{})
        with patch('login.permissions.authenticate_request',return_value=account), \
             patch.dict(weekly.SOURCE_MODELS,{'commercial':model}), \
             patch.object(weekly,'read_dashboard_weekly',return_value={'modules':[],'weeks':[],'selectedWeek':None}) as read:
            response = weekly.dashboard_weekly(request,kind='commercial',pk=265)
        self.assertEqual(response.status_code,200)
        self.assertNotIn('home_projection',read.call_args.kwargs)

    def test_home_failure_preserves_errors_and_post_is_not_a_read(self):
        account = SimpleNamespace(id=1,role='learner',subject_id=265)
        model = MagicMock()
        model.DoesNotExist = type('Missing',(Exception,),{})
        for method,error,expected in [('get',DatabaseError('offline'),503),
                ('get',weekly.ServiceError('Identity review','identity_review_required',409),409),('post',None,405)]:
            cache.clear()
            request = getattr(RequestFactory(),method)('/learner_api/studio/commercial/265/home/')
            request.login_account = account
            with patch('login.permissions.authenticate_request',return_value=account), \
                 patch.dict(weekly.SOURCE_MODELS,{'commercial':model}), \
                 patch.object(weekly,'read_dashboard_weekly',side_effect=error) as read:
                response = weekly.dashboard_weekly(request,kind='commercial',pk=265,home_projection=True)
            self.assertEqual(response.status_code,expected)
            if expected == 405: read.assert_not_called()
            else: self.assertIn('error',json.loads(response.content))

    def test_empty_home_uses_id_membership_and_never_loads_assignment_tree(self):
        source = SimpleNamespace(pk=265)
        profile = SimpleNamespace(pk=17,enrolment_id=265)
        with patch.object(weekly.canonical_learning,'require_profile',return_value={'id':17, 'learner_type':'commercial'}), \
             patch('learner_api.studio_eligibility.require_studio_module',return_value='M1'), \
             patch.object(weekly,'learner_profile_for_source',return_value=profile), \
             patch('learner_api.studio_scope.add_week_presentation') as presentation, \
             patch.object(weekly,'read_weekly_learning',return_value={'modules':[],'weeks':[],'selectedWeek':None}) as read:
            weekly.read_dashboard_weekly(source,265,module_navigation=True,home_projection=True)
        presentation.assert_not_called()
        self.assertTrue(read.call_args.kwargs['include_weeks'])
        self.assertTrue(read.call_args.kwargs['module_navigation'])
