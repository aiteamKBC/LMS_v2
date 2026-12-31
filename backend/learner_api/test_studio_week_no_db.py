"""Studio explicit weeks and metadata; legacy contract remains untouched."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase
from . import dashboard_weekly as weekly
from . import weekly_presentation as presentation


class StudioWeekTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_only_studio_route_accepts_week_query(self):
        for studio in (False, True):
            cache.clear()
            account=SimpleNamespace(id=1,role='learner',subject_id=265)
            model=MagicMock(); model.DoesNotExist=type('Missing',(Exception,),{})
            request=RequestFactory().get('/learner_api/studio/commercial/265/home/?moduleId=M1&weekId=slot:M1:2&preferCurrent=0')
            request.login_account=account
            with patch('login.permissions.authenticate_request',return_value=account), \
                 patch.dict(weekly.SOURCE_MODELS,{'commercial':model}), \
                 patch.object(weekly,'read_dashboard_weekly',return_value={'modules':[],'weeks':[],'selectedWeek':None}) as read:
                response=weekly.dashboard_weekly(request,kind='commercial',pk=265,home_projection=studio)
            self.assertEqual(response.status_code,200)
            self.assertEqual(read.call_args.kwargs['week_id'],'slot:M1:2' if studio else None)
            if studio:
                self.assertTrue(read.call_args.kwargs['module_navigation'])
                self.assertFalse(read.call_args.kwargs['prefer_current'])

    def test_explicit_week_retains_rail_and_exact_selection_without_full_tree(self):
        source=SimpleNamespace(pk=265); profile=SimpleNamespace(pk=17,enrolment_id=265)
        payload={'modules':[{'id':'M1'}], 'weeks':[{'id':'M1:2','moduleId':'M1','weekId':'W2','kind':'live-session','slotNumber':2}],
                 'selectedWeek':{'weekId':'M1:2','activities':[]}}
        with patch.object(weekly.canonical_learning,'require_profile',return_value={'id':17, 'learner_type':'commercial'}), \
             patch('learner_api.studio_eligibility.require_studio_module',return_value='M1'), \
             patch.object(weekly,'learner_profile_for_source',return_value=profile), \
             patch('learner_api.studio_scope.add_week_presentation') as presentation, \
             patch.object(weekly,'read_weekly_learning',return_value=payload) as read:
            self.assertEqual(weekly.read_dashboard_weekly(source,265,module_id='M1',week_id='slot:M1:2',
                home_projection=True,module_navigation=True,prefer_current=False),payload)
            presentation.assert_called_once()
            self.assertEqual(read.call_args.args[1],'M1:2')
            self.assertTrue(read.call_args.kwargs['include_weeks'])
            self.assertFalse(read.call_args.kwargs['prefer_current'])
            for invalid in ('slot:OTHER:2','slot:M1:0','invalid'):
                with self.assertRaises(weekly.ServiceError):
                    weekly.read_dashboard_weekly(source,265,module_id='M1',week_id=invalid,home_projection=True)
            read.assert_called_once()

    def test_studio_metadata_is_opt_in_and_decoder_preserves_explicit_role(self):
        legacy={'source_content_type':'point_narrated','pointNumber':3,'navigationOnly':True,
                'sourceSectionTitle':'Week 11 | 03 - Reporting for decisions','masterstudyMaterialId':123}
        for encoded in (legacy,json.dumps(legacy),json.dumps(json.dumps(legacy))):
            row={'id':'C1','title':'Week 11 | 03 - Reporting for decisions','presentation':{'legacySettings':encoded}}
            with patch.object(presentation.canonical_learning,'query',return_value=[row]):
                default=presentation.weekly_presentation('M1','W1',['C1'])
                studio=presentation.weekly_presentation('M1','W1',['C1'],studio=True)
            self.assertNotIn('studio',default['C1'])
            self.assertEqual({k:v for k,v in studio['C1'].items() if k!='studio'},default['C1'])
            self.assertEqual(studio['C1']['studio'],{'navigationOnly':True,'guideTitle':row['title'],
                'sourceSectionTitle':legacy['sourceSectionTitle'],'sourceMaterialId':123})

    def test_unassigned_metadata_and_non_boolean_guides_are_not_exposed(self):
        self.assertEqual(presentation.studio_fields({'navigationOnly':'true','masterstudyMaterialId':True},'Song'),{})
        with patch.object(presentation.canonical_learning,'query',return_value=[{'id':'OTHER','title':'Other','presentation':{}}]) as query:
            self.assertEqual(presentation.weekly_presentation('M1','W1',['C1'],studio=True),{})
        self.assertEqual(query.call_args.args[1],['M1','W1',['C1']])

    def test_stakeholder_weekly_roles_across_all_copies_and_teaching_weeks(self):
        for module in presentation.STAKEHOLDER_MODULES:
            for number in range(1, 15):
                for role in presentation.WEEKLY_ROLES:
                    legacy = {'source_content_type': role, 'parent_activity_id': f'M01-W{number:02d}', 'teachingWeek': number}
                    for encoded in (legacy, json.dumps(legacy), json.dumps(json.dumps(legacy))):
                        with self.subTest(module=module, week=number, role=role, encoded=type(encoded).__name__):
                            settings = {'legacySettings': encoded}
                            self.assertEqual(presentation.studio_fields(settings, 'Assigned resource', module_id=module), {'studio': {'weeklyRole': role}})
                            self.assertEqual(presentation.presentation_fields(settings), {'sourceContentType': role})

    def test_weekly_role_requires_verified_scope_parent_and_absent_point_number(self):
        legacy = {'source_content_type': 'podcast', 'parent_activity_id': 'M01-W05', 'teachingWeek': 5}
        module = 'MOD-KBC-PMP-M01-SMR'
        for change in ({'pointNumber': 1}, {'pointNumber': 0}, {'pointNumber': '1'},
                       {'parent_activity_id': 'M01-W05-P01'}, {'parent_activity_id': 'M01-W06'},
                       {'parent_activity_id': None}, {'teachingWeek': '5'}, {'teachingWeek': True},
                       {'source_content_type': 'point_narrated'}, {'source_content_type': []}):
            with self.subTest(change=change):
                self.assertEqual(presentation.studio_fields({'legacySettings': {**legacy, **change}}, 'Podcast of the Week', module_id=module), {})
        self.assertEqual(presentation.studio_fields({'legacySettings': legacy}, 'Podcast of the Week', module_id='OTHER'), {})
        self.assertEqual(presentation.studio_fields({'legacySettings': '{broken'}, 'Podcast of the Week', module_id=module), {})
        self.assertEqual(presentation.studio_fields({'source_content_type': 'point_narrated', 'legacySettings': legacy}, 'Podcast of the Week', module_id=module), {})

    def test_weekly_role_is_studio_only_and_keeps_tab_contract(self):
        settings = {'legacySettings': json.dumps({'source_content_type': 'song', 'parent_activity_id': 'M01-W05', 'teachingWeek': 5})}
        row = {'id': 'ASSIGNED-SONG', 'title': 'Assigned song video', 'presentation': settings}
        with patch.object(presentation.canonical_learning, 'query', return_value=[row]) as query:
            tab = presentation.weekly_presentation('MOD-KBC-PMP-M01-SMR', 'PHYSICAL-W5', ['ASSIGNED-SONG'])
            self.assertNotIn("'teachingWeek'", query.call_args.args[0])
            studio = presentation.weekly_presentation('MOD-KBC-PMP-M01-SMR', 'PHYSICAL-W5', ['ASSIGNED-SONG'], studio=True)
        self.assertEqual(tab, {'ASSIGNED-SONG': {'sourceContentType': 'song'}})
        self.assertEqual(studio['ASSIGNED-SONG'], {**tab['ASSIGNED-SONG'], 'studio': {'weeklyRole': 'song'}})

    def test_point_parent_cannot_be_promoted_to_weekly_hero(self):
        for parent, expected in [('M01-W05', True), ('M01-W05-P01', False)]:
            row = {'id': 'POSTER', 'title': 'Assigned poster', 'presentation': {'legacySettings': {
                'source_content_type': 'poster', 'parent_activity_id': parent, 'teachingWeek': 5,
            }}}
            with patch.object(presentation.canonical_learning, 'query', return_value=[row]), \
                 patch.object(presentation, 'poster_fields', return_value={'url': '/curriculum_api/curriculum/uploads/poster.pdf'}) as poster:
                result = presentation.weekly_presentation('MOD-KBC-PMP-M01-SMR', 'W5', ['POSTER'], studio=True)
            self.assertEqual('poster' in result['POSTER'].get('studio', {}), expected)
            self.assertEqual(poster.call_count, int(expected))
