"""Read budgets and canonical parity for the remaining measured latency work."""
from copy import deepcopy
from unittest.mock import MagicMock, patch

from django.db import DatabaseError
from django.test import SimpleTestCase
from . import teams_attendance as teams, learner_detail, canonical_learning as canonical
from .current_learning import is_unsynchronised_direct_save


class RemainingLatencyTests(SimpleTestCase):
    def test_reviewed_alias_and_identity_link_reads_are_one_select(self):
        cursor = MagicMock()
        cursor.fetchall.return_value = [('alias','M1','alias@example.test','learner@example.test'),
                                       ('link','O1','A1','learner@example.test')]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch.object(teams, 'connections', {'enrolment':connection}):
            aliases, links = teams._attendance_review_rows('enrolment', ['M1'], ['O1'])
        self.assertEqual(aliases, [('M1','alias@example.test','learner@example.test')])
        self.assertEqual(links, [('O1','A1','learner@example.test')])
        self.assertEqual(cursor.execute.call_count, 1)
        self.assertEqual(cursor.execute.call_args.args[1], [['M1'], ['O1']])
        self.assertIn('UNION ALL', cursor.execute.call_args.args[0])

    def test_missing_optional_review_table_preserves_independent_fallbacks(self):
        error = DatabaseError('synthetic missing table')
        error.sqlstate = '42P01'
        cursor = MagicMock()
        cursor.execute.side_effect = error
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch.object(teams, 'connections', {'enrolment':connection}), \
             patch.object(teams, '_attendance_alias_rows', return_value=[('M1','a','b')]) as aliases, \
             patch.object(teams, '_attendance_identity_link_rows', return_value=[]) as links:
            self.assertEqual(teams._attendance_review_rows('enrolment',['M1'],['O1']), ([('M1','a','b')],[]))
        aliases.assert_called_once_with('enrolment',['M1'])
        links.assert_called_once_with('enrolment',['O1'])

    def test_transport_and_permission_errors_do_not_become_empty_evidence(self):
        cursor = MagicMock()
        cursor.execute.side_effect = DatabaseError('synthetic failure')
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch.object(teams, 'connections', {'enrolment':connection}), \
             patch.object(teams, '_attendance_alias_rows') as fallback:
            with self.assertRaises(DatabaseError):
                teams._attendance_review_rows('enrolment',['M1'],['O1'])
        fallback.assert_not_called()

    def native(self, batched, duplicate=False, cached=None):
        settings = ({'_ambiguousQuizLink':True} if duplicate else
                    {'linkedQuizId':10,'_normalizedQuizLink':True}) if batched else {'linkedQuizId':10}
        component = ('C1','W1','M1','quiz','Final test','',settings,None,0,None,False,None,False)
        cursor = MagicMock()
        metadata = ('C1',10,10,'Final test',5,20,'minutes')
        if batched:
            cursor.fetchall.side_effect = [[component]] + (
                [[('C1',10),('C1',10)], [('C1',10)]] if duplicate else [])
        else:
            cursor.fetchall.side_effect = [[component], [('C1',10)], [(10,'Final test',5,20,'minutes')]]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        resolved = {'module_titles':{'M1':'Module'}, 'weeks':[('W1','M1','Week 1',1,0)]}
        if cached is not None:
            resolved['quiz_meta'] = cached
        with patch.object(learner_detail,'connections',{'enrolment':connection}):
            _, _, components = learner_detail._resolve_from_master([],[],[],assigned_modules=[{'moduleId':'M1'}],
                identities_only=True,catalogue_facts=batched,live_session_ids=False,
                resolved_metadata=resolved,strict=True,include_presentation=not batched)
        return components, cursor

    def test_native_quiz_links_and_metadata_use_one_select_instead_of_three(self):
        before, old = self.native(False)
        after, new = self.native(True)
        self.assertEqual(old.execute.call_count, 3)
        self.assertEqual(new.execute.call_count, 1)
        for key in ('componentId','isQuiz','moduleId','weekId'):
            self.assertEqual(before[0][key], after[0][key])
        self.assertEqual(after[0]['quizMeta'], {'quizId':10})
        component_sql, component_params = new.execute.call_args_list[0].args
        self.assertIn('module_catalogue_id = ANY(%s)', component_sql)
        self.assertIn('EXISTS (SELECT 1 FROM curriculum.weeks visible_parent', component_sql)
        self.assertEqual(component_params, [['M1']])
        self.assertIn('FROM curriculum.quiz_component_links normalized', component_sql)

    def test_catalogue_identity_sql_does_not_transfer_activity_detail_fallbacks(self):
        _, cursor = self.native(True)
        sql = cursor.execute.call_args_list[0].args[0]
        self.assertNotIn('_pointLegacySettings', sql)
        self.assertNotIn('_audioAlternativeLegacy', sql)
        self.assertIn('linkedLiveSessionComponentId', sql)
        self.assertIn("'_cataloguePlayable'", sql)
        self.assertNotIn("'resourceUrl',settings_json->'resourceUrl'", sql)

    def test_joined_quiz_read_retains_already_resolved_request_metadata(self):
        cached = {10:{'quizId':10,'title':'Request-local title','questions':99,'duration':20,'timeUnit':'minutes'}}
        actual, _ = self.native(True, cached=cached)
        self.assertEqual(actual[0]['quizMeta'], cached[10])

    def test_duplicate_quiz_links_keep_original_reader_and_metadata(self):
        actual, cursor = self.native(True, duplicate=True)
        self.assertEqual(actual[0]['quizMeta'], {'quizId':10})
        self.assertEqual(cursor.execute.call_count, 3)  # Ambiguity probe plus unchanged link fallback.
        self.assertIn('SELECT link.component_id, link.quiz_id', cursor.execute.call_args_list[2].args[0])

    def test_segment_presence_preserves_direct_save_and_accepted_hour_rules(self):
        for accepted in (False, True):
            for seconds in (None, 0, 3600):
                for count in (0, 1, 100):
                    row = {'id':1, 'kind':'component', 'component_ref':'C1','component_type':'reading',
                        'time_tracking_source':'direct', 'source_system':'', 'accepted':accepted,
                        'actual_seconds':seconds,'segments':[{'id':i} for i in range(count)]}
                    projected = {**deepcopy(row), 'segments':[{}] if count else []}
                    self.assertEqual(is_unsynchronised_direct_save(row), is_unsynchronised_direct_save(projected))
                    self.assertEqual(canonical.counts_as_actual(row), canonical.counts_as_actual(projected))
                    self.assertEqual(canonical.recorded_seconds(row), canonical.recorded_seconds(projected))

    def test_only_catalogue_collapses_segment_ids_and_keeps_learner_scope(self):
        with patch.object(canonical,'query',return_value=[]) as query, \
             patch.object(canonical,'current_records',return_value=[]):
            canonical.entries_for({'id':9},catalogue_summary=True)
            catalogue, catalogue_params = next(call.args for call in query.call_args_list
                             if 'reporting_segments AS' in call.args[0])
            query.reset_mock()
            canonical.entries_for({'id':9},training_summary=True)
            other = next(call.args[0] for call in query.call_args_list
                         if 'reporting_segments AS' in call.args[0])
        self.assertIn("'[{}]'::jsonb AS payload", catalogue)
        self.assertNotIn('jsonb_agg(jsonb_build_object(\'id\',s.id)',catalogue)
        self.assertIn('p.learner_id=s.learner_id',catalogue)
        self.assertIn('progress.learner_id=ANY(%s)',catalogue)
        self.assertEqual(catalogue_params, [[9]])
        self.assertIn("jsonb_agg(jsonb_build_object('id',s.id)",other)

    def test_shared_result_read_is_scoped_to_relevant_occurrences(self):
        from curriculum_api import session_results
        with patch.object(session_results,'read',return_value=[]) as read:
            self.assertEqual(session_results.result_rows({'id':'S1'},attendance_only=True,
                occurrence_ids=['O2','O1','O1']), [])
        read.assert_called_once_with('SELECT * FROM curriculum.live_session_occurrences WHERE live_session_id=%s AND id=ANY(%s) ORDER BY session_number,id', ['S1',['O1','O2']])
