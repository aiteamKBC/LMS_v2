"""Studio-only author/read boundaries; every database/external boundary mocked."""
import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch
from django.db import DatabaseError, OperationalError
from django.test import RequestFactory, SimpleTestCase
from django.http import JsonResponse
from curriculum_api.catalogue.tests.parity.composition_test_support import composition_patch
from curriculum_api.catalogue.api import web_week_points as author
from curriculum_api.catalogue.api.studio_week_points import studio_week_points
from . import studio_points as learner


class StudioPointsTests(SimpleTestCase):
    points = [{'id':'P1','title':'Approved topic','componentIds':['R1']}]

    def author_request(self, role='staff', access='curriculum', method='put', csrf=True, archived=None, payload=None):
        account = SimpleNamespace(id=1,role=role,subject_id=7) if role else None
        request = getattr(RequestFactory(),method)('/studio-points/',
            data=json.dumps(payload if payload is not None else {'points':self.points,'expectedRevision':0}) if method=='put' else {},content_type='application/json')
        request.login_account = account
        request._dont_enforce_csrf_checks = csrf
        with patch('login.permissions.authenticate_request',return_value=account), \
             patch('login.permissions._accesses_of',return_value={access}), \
             patch('curriculum_api.module_hours.stored_module',return_value=('M1',{})), \
             patch.object(author.transaction,'atomic',return_value=nullcontext()), \
             patch.object(author,'saved_week',return_value=[{'id':'R1','title':'Reading','type':'reading'}]), \
             patch.object(author,'read_configurations',return_value={}), \
             patch.object(author,'save_configuration',return_value=1) as save, \
             composition_patch('curriculum_api.views.lock_module_structure_row'), \
             composition_patch('curriculum_api.views.authoring_module_exists',return_value={'title':'Module'}), \
             composition_patch('curriculum_api.views.archived_programme_module_edit_error',return_value=archived):
            response=studio_week_points(request,module_id='M1',week_id='W1')
        return response,save

    def test_authorized_editor_and_csrf(self):
        response,save=self.author_request()
        self.assertEqual(response.status_code,200)
        save.assert_called_once_with('M1','W1',self.points,0,1)
        response,save=self.author_request(csrf=False)
        self.assertEqual(response.status_code,403);save.assert_not_called()

    def test_forbidden_author_roles_and_missing_access_never_write(self):
        for role,access,status in [('learner','curriculum',403),('employer','curriculum',403),('staff','enrolment',403),(None,'curriculum',401)]:
            response,save=self.author_request(role=role,access=access)
            self.assertEqual(response.status_code,status);save.assert_not_called()

    def test_get_is_read_only_and_preserves_zero_revision(self):
        response,save=self.author_request(method='get')
        self.assertEqual(json.loads(response.content)['revision'],0)
        self.assertEqual(response['Cache-Control'],'private, no-store');save.assert_not_called()

    def test_archived_programme_refusal_precedes_write(self):
        response,save=self.author_request(archived=JsonResponse({'error':'Archived'},status=400))
        self.assertEqual(response.status_code,400);save.assert_not_called()

    def test_extra_payload_fields_rejected(self):
        response,save=self.author_request(payload={'points':self.points,'expectedRevision':0,'updated_by':999})
        self.assertEqual(response.status_code,400);save.assert_not_called()

    def test_learner_read_ownership_for_both_kinds(self):
        for kind in ('commercial','apprenticeship'):
            for role,subject,status in [('learner',7,200),('learner',8,404),('staff',8,200),('employer',7,403)]:
                account=SimpleNamespace(role=role,subject_id=subject)
                request=RequestFactory().get('/studio-points/');request.login_account=account
                with patch('login.permissions.authenticate_request',return_value=account), \
                     patch.object(learner,'learner_points',return_value={'weeks':{}}) as read:
                    response=learner.studio_points(request,kind=kind,pk=7)
                self.assertEqual(response.status_code,status)
                self.assertEqual(read.call_count,int(status==200))

    def test_failed_read_remains_visible_and_does_not_fabricate_success(self):
        account=SimpleNamespace(role='learner',subject_id=7)
        request=RequestFactory().get('/studio-points/');request.login_account=account
        with patch('login.permissions.authenticate_request',return_value=account), \
             patch.object(learner,'learner_points',side_effect=DatabaseError()):
            response=learner.studio_points(request,kind='commercial',pk=7)
        self.assertEqual(response.status_code,503)

    def test_database_failure_logs_safe_code_without_private_details(self):
        account=SimpleNamespace(role='learner',subject_id=7)
        request=RequestFactory().get('/studio-points/');request.login_account=account
        cause=Exception('private SQL parameters and connection details')
        cause.sqlstate='57014'
        error=OperationalError('private SQL parameters and connection details')
        error.__cause__=cause
        with patch('login.permissions.authenticate_request',return_value=account), \
             patch.object(learner,'learner_points',side_effect=error), \
             self.assertLogs(learner.logger,level='ERROR') as logs:
            response=learner.studio_points(request,kind='commercial',pk=7)
        self.assertEqual(response.status_code,503)
        self.assertEqual(response['Cache-Control'],'private, no-store')
        self.assertEqual(json.loads(response.content),{'error':'Studio Points could not be loaded. Assigned activities remain available.'})
        self.assertEqual(len(logs.records),1)
        self.assertIn('type=OperationalError sqlstate=57014',logs.output[0])
        self.assertNotIn('private SQL',logs.output[0])
        self.assertIsNone(logs.records[0].exc_info)

    def test_shared_configuration_preserves_order_empty_points_and_assigned_visibility(self):
        rows=[{'id':'R1','week_id':'W1','module_catalogue_id':'M1'}]
        points=[{'id':'EMPTY','title':'Intentionally empty','componentIds':[]},
                {'id':'P1','title':'Approved topic','componentIds':['FOREIGN','R1']}]
        shared={'W1':{'moduleId':'M1','points':points}}
        with patch.object(learner.canonical_learning,'require_profile',return_value={'id':10,'learner_type':'commercial'}), \
             patch.object(learner.canonical_learning,'query',return_value=rows), \
             patch.object(learner,'read_configurations',return_value=shared) as read:
            result=learner.learner_points('commercial',7)['weeks']['W1']['points']
            self.assertEqual(result,[points[0],dict(points[1],componentIds=['R1'])])
            read.assert_called_once_with({'W1'})
            self.assertEqual(points[1]['componentIds'],['FOREIGN','R1'])
            shared['W1']['moduleId']='OTHER'
            self.assertEqual(learner.learner_points('commercial',7),{'weeks':{}})

    def test_compatibility_endpoint_is_same_secured_handler(self):
        self.assertIs(studio_week_points,author.week_points)

    def test_existing_teams_and_reference_deletion_guards_still_precede_mutations(self):
        import inspect
        from curriculum_api.catalogue.api.lifecycle_commands import permanent_module_delete_response
        for blocked_by in ('module_teams_calendar_block_response', 'permanent_delete_reference_refusal'):
            ports = {name: Mock() for name in inspect.signature(permanent_module_delete_response).parameters
                     if name != 'module_row'}
            ports['clean_str'] = lambda value: value
            ports['curriculum_row_effectively_deleted'].return_value = True
            ports['module_teams_calendar_block_response'].return_value = None
            ports['permanent_delete_reference_refusal'].return_value = None
            refusal = JsonResponse({'error': 'Existing relationship prevents deletion'}, status=409)
            ports[blocked_by].return_value = refusal
            self.assertIs(permanent_module_delete_response({'module_catalogue_id': 'M1'}, **ports), refusal)
            ports['transaction'].atomic.assert_not_called()
            ports['delete_rows'].assert_not_called()
