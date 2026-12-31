"""Teaching context uses the canonical rail without reading personal evidence."""
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch
from django.test import SimpleTestCase
from old_otjh.service import ServiceError
from learner_api.studio_read_context import studio_read_scope, current_studio_read
from . import teaching_context
from .tests_week_reference import week
from .tools import compact_context


class TeachingScopeTests(SimpleTestCase):
    def test_both_types_use_owned_metadata_and_keep_personal_state_unknown(self):
        for kind in ('commercial','apprenticeship'):
            first, target = week(12,'Week 11'), week(15,'Week 12')
            prepared = Mock(complete=False, navigation={'weeks':[first,target]})
            prepared.context.source._studio_plan_facts={'module_titles':{'M':'Synthetic Module'}}
            account=SimpleNamespace(role='learner',subject_id=7)
            rows=[{'id':'C1','title':'Synthetic reading','type':'reading','isQuiz':False,'contentAvailable':True}]
            with self.subTest(kind=kind), studio_read_scope() as state:
                state['plans'][(kind,7,id(prepared.context.source))]=prepared
                with patch('learner_api.studio_eligibility.require_studio_module',return_value='M') as gate, \
                        patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':kind}), \
                        patch('learner_api.canonical_learning.query',return_value=rows) as query, \
                        patch('learner_api.weekly_presentation.weekly_presentation',return_value={}), \
                        patch('curriculum_api.web_week_points.read_configurations',return_value={}), \
                        patch.object(teaching_context,'resolve') as full:
                    result=teaching_context.resolve_teaching(account,kind,7,
                        {'moduleId':'M','weekId':'slot:M:12','activityId':'OLD'},question='Explain Week 12')
                gate.assert_called_once_with(kind,7,'M')
                full.assert_not_called();prepared.read.assert_not_called()
                self.assertEqual(result['_physicalWeekId'],target['weekId'])
                self.assertEqual(result.assignment_scope.components,frozenset(['C1']))
                self.assertIsNone(result['activities'][0]['status'])
                self.assertIsNone(result['activeActivityId'])
                self.assertEqual(compact_context(result),{'moduleTitle':'Synthetic Module','weekTitle':'Week 12',
                    'weekNumber':12,'deliverySlotNumber':15})
                self.assertNotIn('assignment_scope',json.dumps(result))
                sql,params=query.call_args.args
                self.assertIn('HAVING count(*)=1',sql)
                self.assertIn('free_component_ref IS NULL',sql)
                self.assertEqual(params,[101,'M',target['weekId'],'M',target['weekId'],'M',target['weekId']])
            self.assertIsNone(current_studio_read())

    def test_generated_or_missing_prepared_rail_keeps_existing_full_reader(self):
        for complete in (None,True):
            with self.subTest(complete=complete),studio_read_scope() as state:
                if complete is not None:
                    state['plans'][('commercial',7,123)]=Mock(complete=complete)
                with patch.object(teaching_context,'resolve',return_value={}) as full:
                    result=teaching_context.resolve_teaching(SimpleNamespace(role='learner',subject_id=7),
                        'commercial',7,{'moduleId':'M','weekId':'slot:M:12'},question='Explain the topic')
                full.assert_called_once();self.assertTrue(result['_teachingOnly'])

    def test_revoked_eligibility_and_cross_owner_fail_before_metadata(self):
        for subject in (7,99):
            with self.subTest(subject=subject),studio_read_scope() as state:
                state['plans'][('commercial',7,123)]=Mock(complete=False)
                with patch('learner_api.studio_eligibility.require_studio_module',
                        side_effect=ServiceError('Unavailable','studio_ineligible',403)), \
                        patch('learner_api.canonical_learning.query') as query:
                    with self.assertRaises(ServiceError):
                        teaching_context.resolve_teaching(SimpleNamespace(role='learner',subject_id=subject),
                            'commercial',7,{'moduleId':'M','weekId':'slot:M:12'})
                query.assert_not_called()

    def test_changed_type_and_unowned_week_cannot_use_prepared_metadata(self):
        prepared=Mock(complete=False,navigation={'weeks':[week(12,'Week 11')]})
        for kind,selection in [('apprenticeship',{'moduleId':'M','weekId':'slot:M:12'}),
                ('commercial',{'moduleId':'M','weekId':'slot:M:99'})]:
            with self.subTest(kind=kind), patch('learner_api.canonical_learning.require_profile',
                    return_value={'id':101,'learner_type':'commercial'}),patch('learner_api.canonical_learning.query') as query:
                with self.assertRaises(ServiceError):
                    teaching_context.from_prepared(SimpleNamespace(role='learner',subject_id=7),kind,7,selection,'',prepared)
                query.assert_not_called()
