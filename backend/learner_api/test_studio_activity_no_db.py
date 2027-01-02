from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from django.test import SimpleTestCase, RequestFactory
from old_otjh.service import ServiceError
from login import permissions
from . import studio_activity, learner_detail


def payload():
    return dict(id='19',components=[dict(componentId='P',type='powerpoint',moduleId='M',weekId='W',module='Module',
        expectedOtjh=1,reflectionRequired=True,ksbMappings=[dict(code='K1')],previousLearning={'completed':True})],
        modules=['Module','Other'],week=[dict(moduleId='M',weekId='W'),dict(moduleId='M',weekId='OTHER')],
        ksbs=[dict(code='K1')],componentProgress=[dict(componentId='P',seconds=23),dict(componentId='OTHER')],
        componentMarkingStatus={'P':{'status':'accepted'},'OTHER':{'status':'referred'}},
        learningAccess={'open':True},accessGate={'blocked':False},activityFeed=['unused'])


class StudioPresentationTests(SimpleTestCase):
    def setUp(self):
        self.gate=self.enterContext(patch('learner_api.studio_eligibility.require_studio_module',return_value='M'))
        self.query=self.enterContext(patch('learner_api.canonical_learning.query',return_value=[{'id':'P','module_catalogue_id':'M'}]))
        self.build=self.enterContext(patch.object(studio_activity,'build_learner_detail',side_effect=lambda *a,**kw:deepcopy(payload())))
    def test_exact_read_only_scope_and_selected_learning_values_preserved(self):
        for kind in ('commercial','apprenticeship'):
            source=SimpleNamespace(learner_type=kind)
            actual=studio_activity.read_studio_activity(source,19,'P')
            self.build.assert_called_with(source,19,compact=True,read_only=True,activity_component_id='P',studio_presentation_module='M')
            for key in ('components','ksbs','accessGate','learningAccess'):
                self.assertEqual(actual[key],payload()[key])
            self.assertEqual(actual['componentProgress'],[dict(componentId='P',seconds=23)])
            self.assertEqual(actual['componentMarkingStatus'],{'P':{'status':'accepted'}})
            self.assertEqual(len(actual['week']),1)
            self.assertNotIn('activityFeed',actual)
    def test_preserves_dev_access_without_current_module_allowlist(self):
        self.gate.side_effect=ServiceError('Unavailable','studio_ineligible',403)
        result=studio_activity.read_studio_activity(SimpleNamespace(learner_type='commercial'),19,'P')
        self.assertEqual(result['components'][0]['componentId'],'P')
        self.gate.assert_not_called()
        self.build.assert_called_once()
    def test_unassigned_component_is_rejected_by_canonical_assignment_builder(self):
        self.build.side_effect=learner_detail.ActivityComponentNotFound()
        with self.assertRaises(ServiceError):
            studio_activity.read_studio_activity(SimpleNamespace(learner_type='commercial'),19,'P')
    def test_wrong_type_module_missing_and_duplicate_component_fail_closed(self):
        for rows in ([],[dict(payload()['components'][0],type='video')],[dict(payload()['components'][0],moduleId='OTHER')],payload()['components']*2):
            self.build.side_effect=lambda *a,**kw:dict(payload(),components=rows)
            with self.subTest(rows=rows),self.assertRaises(ServiceError):
                studio_activity.read_studio_activity(SimpleNamespace(learner_type='commercial'),19,'P')
    def test_unassigned_curriculum_component_cannot_reach_builder(self):
        self.query.return_value=[]
        with self.assertRaises(ServiceError):studio_activity.read_studio_activity(SimpleNamespace(learner_type='commercial'),19,'P')
        self.build.assert_not_called()

    def test_source_projection_rejects_arbitrary_column_names(self):
        with self.assertRaises(ValueError):studio_activity.plan_projection_sql('untrusted_column')

    def test_source_projection_only_changes_the_loaded_instance(self):
        model=MagicMock();query=model.all_learners.defer.return_value
        query.annotate.return_value=query
        source=SimpleNamespace(_studio_training_plan=[],_studio_learning_plan=None)
        query.get.return_value=source
        self.assertIs(studio_activity.load_studio_source(model,19),source)
        self.assertEqual(source.training_plan,[]);self.assertIsNone(source.learning_plan)
        query.get.assert_called_once_with(pk=19)
        model.all_learners.update.assert_not_called();query.update.assert_not_called()


class StudioPresentationEndpointTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch.dict('os.environ',{'LEARNER_API_REQUIRE_AUTH':'1'}))
        model=MagicMock();model.DoesNotExist=LookupError
        self.enterContext(patch.dict(learner_detail.SOURCE_MODELS,{'commercial':model,'apprenticeship':model}))
        self.read=self.enterContext(patch.object(studio_activity,'read_studio_activity',return_value=payload()))
    def call(self,role,subject=19,kind='commercial',component='P'):
        account=SimpleNamespace(role=role,subject_id=subject,subject_type='learner' if role=='learner' else 'staff') if role else None
        request=RequestFactory().get('/',{'content':'studio-presentation','component_id':component})
        with patch.object(permissions,'authenticate_request',side_effect=lambda req:(setattr(req,'login_account',account),account)[1]):
            return learner_detail.learner_detail(request,kind=kind,pk=19)
    def test_both_learner_types_and_staff_admin_keep_authorization(self):
        for kind in ('commercial','apprenticeship'):
            for role in ('learner','staff','admin'):
                response=self.call(role,kind=kind)
                self.assertEqual(response.status_code,200)
                self.assertEqual(response['Cache-Control'],'private, no-store')
    def test_cross_learner_anonymous_and_missing_identity_denied(self):
        for role,subject,component in [('learner',20,'P'),(None,19,'P'),('learner',19,'')]:
            self.assertGreaterEqual(self.call(role,subject,component=component).status_code,400)
        self.read.assert_not_called()
