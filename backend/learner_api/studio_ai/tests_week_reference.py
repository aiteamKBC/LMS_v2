import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch, MagicMock
from types import SimpleNamespace

from old_otjh.service import ServiceError
from .week_reference import requested_week, teaching_number
from . import context
from .tools import compact_context


def week(n, title, module='M', kind='live-session'):
    return dict(id=f'{module}:{n}', weekId=f'physical-{module}-{n}', moduleId=module,
                kind=kind, slotNumber=n, weekNumber=n, title=title)


class WeekReferenceTests(TestCase):
    def test_all_production_risk_stakeholder_labels_and_reading_weeks(self):
        rows=json.loads(Path(__file__).with_name('week_reference_fixture.json').read_text(encoding='utf-8'))
        self.assertEqual(len(rows), 102)
        for row in rows:
            owned=[w for w in rows if w['moduleId']==row['moduleId']]
            with self.subTest(module=row['moduleId'], title=row['title']):
                number=teaching_number(row)
                if number is not None:
                    self.assertEqual(requested_week(f'Explain Week {number}.',rows,row['moduleId'],owned[0]),row)
                elif row['kind']=='reading-week':
                    self.assertEqual(requested_week('Summarise this Reading Week.',owned,row['moduleId'],row),row)
                    self.assertIsNone(teaching_number(row))
                else:
                    self.assertIsNone(requested_week('Summarise this week.',owned,row['moduleId'],row))

    def test_explicit_teaching_label_beats_physical_slot_and_active_selection(self):
        chapter11=week(12,'Week 11 — Understanding stakeholders')
        chapter12=week(15,'Week 12 — Engagement')
        question='In the Meridian Project case study "The Missing Reply" in Week 12, what are the three possible reasons for a missing stakeholder response, and what engagement actions would you recommend for each? Cite the Week 12 learning material.'
        self.assertEqual(requested_week(question,[chapter11,chapter12],'M',chapter11),chapter12)

    def test_missing_duplicate_multiweek_and_other_module_fail_closed(self):
        selected=week(12,'Week 11')
        for question,rows in [('Explain Week 12',[selected]),('Explain Week 12',[selected,week(15,'Week 12','OTHER')]),
                              ('Explain Week 12',[week(14,'Week 12'),week(15,'Week 12')]),
                              ('Compare Week 11 and Week 12',[selected,week(15,'Week 12')])]:
            with self.subTest(question=question,rows=rows),self.assertRaises(ServiceError):
                requested_week(question,rows,'M',selected)

    def test_reading_week_never_uses_teaching_week_or_physical_number(self):
        selected=week(12,'Week 11')
        reading=[week(13,'Reading Week',kind='reading-week'),week(14,'Reading Week',kind='reading-week')]
        with self.assertRaises(ServiceError):requested_week('Reading Week',reading+[selected],'M',selected)
        with self.assertRaises(ServiceError):requested_week('Week 13',reading+[selected],'M',selected)

    def test_selected_context_without_number_is_unchanged(self):
        self.assertIsNone(requested_week('What should I study next?',[week(15,'Week 12')],'M',None))

    def test_model_metadata_does_not_call_week12_week15(self):
        result=compact_context(dict(_teachingOnly=True,moduleTitle='Module',weekTitle='Week 12',weekNumber=15,teachingWeekNumber=12))
        self.assertEqual(result['weekNumber'],12)
        self.assertEqual(result['deliverySlotNumber'],15)
        general=compact_context(dict(moduleId='M',moduleTitle='Module',weekId='slot:M:15',weekTitle='Week 12',
            weekNumber=15,teachingWeekNumber=12,activities=[],learningPoints=[],activeActivityId=None))
        self.assertEqual(general['weekNumber'],12)

    def test_resolver_reloads_owned_target_and_clears_other_week_activity(self):
        before,after=week(12,'Week 11'),week(15,'Week 12')
        def plan(w):return dict(weeks=[before,after],modules=[dict(id='M',title='Module')],selectedWeek=dict(weekId=w['id'],activities=[]))
        model=MagicMock()
        with patch.object(context,'authorize'),patch.object(context.canonical_learning,'require_profile',return_value={'id':107,'learner_type':'commercial'}), \
             patch.dict(context.SOURCE_MODELS,{'commercial':model}),patch.object(context,'read_dashboard_weekly',side_effect=[plan(before),plan(after)]) as read, \
             patch.object(context,'read_configurations',return_value={}),patch.object(context,'project_points',return_value={}):
            result=context.resolve(SimpleNamespace(), 'commercial',19,dict(moduleId='M',weekId='slot:M:12',activityId='OLD'),question='Explain Week 12')
        self.assertEqual(result['_physicalWeekId'],after['weekId'])
        self.assertEqual(result['weekId'],'slot:M:15')
        self.assertIsNone(result['activeActivityId'])
        self.assertEqual(read.call_args.kwargs['week_id'],'slot:M:15')
        self.assertEqual(result.assignment_scope.owner,107)
        self.assertEqual(result.assignment_scope.week,after['weekId'])
        self.assertNotIn('assignment_scope',json.dumps(result))

    def test_context_reuses_only_this_requests_matching_prepared_learner(self):
        from learner_api.studio_read_context import studio_read_scope, current_studio_read
        for kind in ('commercial','apprenticeship'):
            selected=week(12,'Week 11')
            plan=dict(weeks=[selected],modules=[dict(id='M',title='Module')],
                selectedWeek=dict(weekId=selected['id'],activities=[]))
            prepared=MagicMock(); source=prepared.context.source
            foreign=MagicMock(); model=MagicMock()
            with self.subTest(kind=kind), studio_read_scope() as state:
                state['plans'][(kind,19,id(source))]=prepared
                state['plans'][(kind,99,id(foreign.context.source))]=foreign
                with patch.object(context,'authorize'),patch.object(context.canonical_learning,'require_profile',
                        return_value={'id':107,'learner_type':kind}),patch.dict(context.SOURCE_MODELS,{kind:model}), \
                        patch.object(context,'read_dashboard_weekly',return_value=plan) as read, \
                        patch.object(context,'read_configurations',return_value={}),patch.object(context,'project_points',return_value={}):
                    result=context.resolve(SimpleNamespace(),kind,19,dict(moduleId='M',weekId='slot:M:12'))
                self.assertIs(read.call_args.args[0],source)
                model.all_learners.only.assert_not_called()
                self.assertEqual(result.assignment_scope.enrolment,19)
            prepared.close.assert_called_once()
            foreign.close.assert_called_once()
            self.assertIsNone(current_studio_read())
