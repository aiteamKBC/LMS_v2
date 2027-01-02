"""Canonical dev ownership with explicit teaching-week routing."""
import json
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase
from old_otjh.service import ServiceError
from . import teaching_context


class TeachingScopeTests(SimpleTestCase):
    def test_both_types_use_owned_metadata_without_personal_evidence(self):
        for kind in ('commercial', 'apprenticeship'):
            row = dict(id='physical-M-12', title='Week 12', ordinal=12, module_title='Synthetic Module',
                       points=[], activities=[dict(id='C1', type='reading', title='Synthetic reading',
                        hours=1, presentation={}, unsupported=False, reading=True, description='content')])
            with (
                self.subTest(kind=kind),
                patch('learner_api.canonical_learning.require_profile', return_value={'id':101,'learner_type':kind}),
                patch.object(teaching_context.Store,'one',return_value=row) as query,
                patch.object(teaching_context,'studio_reading_relationships',return_value={}),
                patch.object(teaching_context,'resolve') as full,
                patch('learner_api.studio_eligibility.require_studio_module') as gate,
            ):
                result=teaching_context.resolve_teaching(SimpleNamespace(role='learner',subject_id=7),kind,7,
                    {'moduleId':'M','weekId':'slot:M:12'})
            gate.assert_not_called()
            full.assert_not_called()
            self.assertEqual(result['_physicalWeekId'],'physical-M-12')
            self.assertEqual(result.assignment_scope.components,frozenset(['C1']))
            self.assertEqual(result.assignment_scope.owner,101)
            self.assertEqual(result['activities'][0]['status'],'unknown')
            self.assertNotIn('assignment_scope',json.dumps(result))
            sql,params=query.call_args.args
            self.assertIn('HAVING count(*)=1',sql)
            self.assertIn('pm.retired_at IS NULL',sql)
            self.assertIn('learner_training_plan_components',sql)
            self.assertEqual(params[:5],[101,'M',12,101,'M'])

    def test_explicit_week_question_uses_authoritative_full_reader(self):
        with (patch.object(teaching_context,'resolve',return_value={'moduleId':'M','weekNumber':12}) as full,
              patch.object(teaching_context.Store,'one') as query):
            account=SimpleNamespace(role='learner',subject_id=7)
            selection={'moduleId':'M','weekId':'slot:M:15'}
            result=teaching_context.resolve_teaching(account,'commercial',7,selection,question='Explain Week 12')
        full.assert_called_once_with(account,'commercial',7,selection,question='Explain Week 12')
        query.assert_not_called()
        self.assertTrue(result['_teachingOnly'])
        self.assertEqual(result['weekNumber'],12)

    def test_cross_owner_and_changed_type_fail_before_metadata(self):
        for subject,kind in ((99,'commercial'),(7,'apprenticeship')):
            with (
                self.subTest(subject=subject,kind=kind),
                patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'commercial'}),
                patch.object(teaching_context.Store,'one') as query,
            ):
                with self.assertRaises(ServiceError):
                    teaching_context.resolve_teaching(SimpleNamespace(role='learner',subject_id=subject),kind,7,
                        {'moduleId':'M','weekId':'slot:M:12'})
                query.assert_not_called()

    def test_unowned_or_retired_week_fails_closed(self):
        with (patch('learner_api.canonical_learning.require_profile',return_value={'id':101,'learner_type':'commercial'}),
              patch.object(teaching_context.Store,'one',return_value=None)):
            with self.assertRaises(ServiceError):
                teaching_context.resolve_teaching(SimpleNamespace(role='learner',subject_id=7),'commercial',7,
                    {'moduleId':'M','weekId':'slot:M:99'})

    def test_generated_week_keeps_existing_full_reader_fallback(self):
        with patch.object(teaching_context.Store,'one') as query:
            result=teaching_context.resolve_teaching(SimpleNamespace(role='learner',subject_id=7),'commercial',7,
                {'moduleId':'M','weekId':'reading:M:12'})
        self.assertIsNone(result)
        query.assert_not_called()
