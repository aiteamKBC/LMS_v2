"""Shared definitions, FK placement migration and course isolation on PostgreSQL."""
from importlib import import_module
import json
import unittest
from uuid import uuid4
from unittest.mock import patch

from django.db import connection, IntegrityError, transaction
from django.test import override_settings

from curriculum_api.catalogue.infrastructure import free_course_quizzes as storage
from curriculum_api.catalogue.application import free_course_quizzes as workflow
from curriculum_api.catalogue.domain.free_course_quizzes import MutationError, assert_owner
from curriculum_api.catalogue.domain.free_course_integrity import _quiz_reference
from learner_api.free_courses_view import _quiz_owner_is_valid
from learner_api import free_course_attempts
from learner_api.models import LearnerProfile, LearnerFreeCourseProgress, LearnerProgressEntry
from .models import QuizPackage
from .tests_history_postgres import execute


class SharedPlacementPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        execute('''CREATE TABLE curriculum.free_courses(id varchar(128) PRIMARY KEY);
            CREATE TABLE curriculum.free_course_weeks(id varchar(128) PRIMARY KEY,course_id varchar(128) REFERENCES curriculum.free_courses(id));
            CREATE TABLE curriculum.free_programme_components(id varchar(128) PRIMARY KEY,
                free_module_id varchar(128) REFERENCES curriculum.free_course_weeks(id),
                settings_json jsonb NOT NULL DEFAULT '{}',updated_at timestamptz,deleted_at timestamptz);
            CREATE UNIQUE INDEX shared_canonical_quiz_uniq ON curriculum.quiz_course_links(quiz_id)
                WHERE free_course_id IS NOT NULL OR free_course_week_id IS NOT NULL''')
        execute('ALTER TABLE curriculum.free_course_weeks ADD COLUMN deleted_at timestamptz')
        with connection.schema_editor() as editor:
            import_module('quiz_api.migrations.0008_free_component_placements').install(None, editor)
            editor.create_model(LearnerFreeCourseProgress)
        execute('''ALTER TABLE curriculum.free_courses ADD COLUMN status text DEFAULT 'active';
            ALTER TABLE curriculum.free_courses ADD COLUMN course_name text DEFAULT 'Synthetic course';
            ALTER TABLE curriculum.free_course_weeks ADD COLUMN title text DEFAULT 'Synthetic week';
            ALTER TABLE curriculum.free_course_weeks ADD COLUMN status text DEFAULT 'active';
            ALTER TABLE curriculum.free_programme_components ADD COLUMN type text DEFAULT 'quiz';
            CREATE TABLE "Learner".learner_free_courses(learner_id bigint,free_course_ref text);
            CREATE TABLE "Learner".subject_activity_attempts(id uuid PRIMARY KEY,learner_id bigint,
                free_component_ref text,source_activity_snapshot jsonb,kind text,definition jsonb,answers jsonb,
                score_percent numeric,passed boolean,completed boolean,submitted_at timestamptz)''')

    def setUp(self):
        self.course, self.week, self.component = [uuid4().hex for _ in range(3)]
        self.quiz = QuizPackage.objects.create(title='Shared definition', week_id='MAIN-WEEK', status='published')
        execute('INSERT INTO curriculum.free_courses(id) VALUES(%s)', [self.course])
        execute('INSERT INTO curriculum.free_course_weeks(id,course_id) VALUES(%s,%s)', [self.week,self.course])
        execute('INSERT INTO curriculum.free_programme_components(id,free_module_id) VALUES(%s,%s)', [self.component,self.week])
        execute('INSERT INTO curriculum.quiz_course_links(quiz_id,module_catalogue_id,week_id) VALUES(%s,%s,%s)',
                [self.quiz.pk,'MAIN-MODULE','MAIN-WEEK'])

    def link(self):
        with transaction.atomic():
            QuizPackage.objects.select_for_update().get(pk=self.quiz.pk)
            storage.link_component(self.quiz.pk,self.course,self.week,{'componentId':self.component,'settings':{'unrelated':True}})

    def test_shared_id_keeps_programme_link_and_exact_free_course_access(self):
        assert_owner(None,'MAIN-WEEK',self.week)
        self.link()
        self.link()
        self.assertEqual(storage.placement_week(self.quiz,self.course),self.week)
        with self.assertRaises(MutationError):
            storage.placement_week(self.quiz,'unassigned-course')
        self.assertTrue(_quiz_owner_is_valid(self.quiz.pk,self.course,self.week))
        self.assertFalse(_quiz_owner_is_valid(self.quiz.pk,'unassigned-course',self.week))
        self.assertEqual(execute('SELECT count(*) FROM curriculum.quiz_free_component_links WHERE quiz_id=%s',[self.quiz.pk])[0][0],1)
        self.assertEqual(execute('SELECT count(*) FROM curriculum.quiz_course_links WHERE quiz_id=%s',[self.quiz.pk])[0][0],2)
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.week_id,'MAIN-WEEK')
        self.assertIsNone(self.quiz.free_course_week_id)
        ref, issues, _ = _quiz_reference({'id':self.component,'free_module_id':self.week},self.course,str(self.quiz.pk),None,
            {str(self.quiz.pk):{'id':self.quiz.pk,'week_id':'MAIN-WEEK','status':'published'}},
            {str(self.quiz.pk):[{'free_course_id':self.course,'free_course_week_id':self.week}]})
        self.assertEqual(issues,[])
        self.assertEqual(ref['classification'],'canonical')

    def test_real_foreign_keys_prevent_dangling_links_and_quiz_deletion(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            execute('INSERT INTO curriculum.quiz_free_component_links VALUES(%s,%s,now(),NULL)',[self.quiz.pk,'missing'])
        self.link()
        with self.assertRaises(IntegrityError), transaction.atomic():
            execute('DELETE FROM curriculum.quizzes WHERE id=%s',[self.quiz.pk])

    def test_unlink_preserves_placement_history_programme_and_other_settings(self):
        self.link()
        with transaction.atomic():
            storage.unlink_component(self.component,{'unrelated':True},self.quiz.pk,self.course,self.week)
        self.assertTrue(execute('SELECT unlinked_at IS NOT NULL FROM curriculum.quiz_free_component_links WHERE quiz_id=%s',[self.quiz.pk])[0][0])
        self.assertEqual(execute('SELECT module_catalogue_id FROM curriculum.quiz_course_links WHERE quiz_id=%s',[self.quiz.pk]),[('MAIN-MODULE',)])
        self.link()
        self.assertTrue(execute('SELECT unlinked_at IS NULL FROM curriculum.quiz_free_component_links WHERE quiz_id=%s',[self.quiz.pk])[0][0])

    def test_unlink_keeps_course_link_while_another_typed_placement_is_active(self):
        other = uuid4().hex
        execute('INSERT INTO curriculum.free_programme_components(id,free_module_id) VALUES(%s,%s)', [other,self.week])
        self.link()
        with transaction.atomic():
            storage.link_component(self.quiz.pk,self.course,self.week,{'componentId':other,'settings':{}})
        # The other component's JSON is cleared: only the typed placement keeps the week using the quiz.
        execute("UPDATE curriculum.free_programme_components SET settings_json='{}' WHERE id=%s", [other])
        course_link = 'SELECT count(*) FROM curriculum.quiz_course_links WHERE quiz_id=%s AND free_course_week_id=%s'
        with transaction.atomic():
            storage.unlink_component(self.component,{},self.quiz.pk,self.course,self.week)
        self.assertEqual(execute(course_link,[self.quiz.pk,self.week])[0][0],1)
        with transaction.atomic():
            storage.unlink_component(other,{},self.quiz.pk,self.course,self.week)
        self.assertEqual(execute(course_link,[self.quiz.pk,self.week])[0][0],0)

    def test_course_delete_counts_historical_placement_that_blocks_component_delete(self):
        from curriculum_api.catalogue.infrastructure import free_course_commands as commands
        self.link()
        with transaction.atomic():
            storage.unlink_component(self.component,{},self.quiz.pk,self.course,self.week)
        # JSON no longer names the quiz, so the old linkedQuizId check would let the delete through.
        self.assertIsNone(execute('SELECT settings_json->>%s FROM curriculum.free_programme_components WHERE id=%s',
                                  ['linkedQuizId',self.component])[0][0])
        counts = commands._dependency_counts(self.course,[self.week],[self.component])
        self.assertEqual(counts['quizPlacements'],1)
        self.assertTrue(any(counts.values()))
        # Proves why: the RESTRICT FK refuses the component delete the guard now prevents.
        with self.assertRaises(IntegrityError), transaction.atomic():
            execute('DELETE FROM curriculum.free_programme_components WHERE id=%s', [self.component])

    def test_existing_free_course_owner_cannot_be_silently_moved(self):
        with self.assertRaises(MutationError):
            assert_owner('OTHER-WEEK','',self.week)

    def _parity_snapshot(self):
        from .migration_readiness import relation_fingerprint
        tables = [('curriculum', name) for name in (
            'quizzes', 'quiz_questions', 'quiz_answers', 'quiz_component_links',
            'quiz_course_links', 'free_programme_components')]
        tables += [('Learner', name) for name in (
            'learner_progress_entries', 'learner_quiz_answers',
            'learner_quiz_chosen_answers', 'learner_quiz_correct_answers',
            'subject_activity_attempts', 'learner_free_course_progress')]
        with connection.cursor() as cursor:
            return {f'{schema}.{table}': relation_fingerprint(cursor, schema, table)
                    for schema, table in tables}

    def test_readiness_inventory_reports_invalid_and_conflicting_references(self):
        from .migration_readiness import reference_inventory
        self.link()
        cases = [None, '', '001', ' 1', '-1', '9223372036854775808', True, {}, [], 'missing']
        ids = []
        for raw in cases:
            component = uuid4().hex
            ids.append(component)
            execute('INSERT INTO curriculum.free_programme_components(id,free_module_id,settings_json) VALUES(%s,%s,%s::jsonb)',
                    [component,self.week,json.dumps({'linkedQuizId':raw})])
        with connection.cursor() as cursor:
            rows = {r['component_id']:r for r in reference_inventory(cursor)}
        self.assertEqual(rows[self.component]['issues'], [])
        for component in ids:
            self.assertTrue(rows[component]['issues'], component)
        self.assertIn('null_reference', rows[ids[0]]['issues'])
        self.assertIn('unmatched_reference', rows[ids[5]]['issues'])
        self.assertIn('invalid_reference_type', rows[ids[6]]['issues'])
        execute('UPDATE curriculum.free_programme_components SET free_module_id=NULL,type=%s,deleted_at=now() WHERE id=%s',
                ['reading',self.component])
        with connection.cursor() as cursor:
            row = next(r for r in reference_inventory(cursor) if r['component_id']==self.component)
        self.assertTrue({'missing_week','missing_course','non_quiz_component','deleted_placement','canonical_scope_conflict'} <= set(row['issues']))

    def test_readiness_migration_preserves_full_rows_and_application_rollback_data(self):
        from .migration_readiness import relationship_errors
        # Populate both histories explicitly; no existing databases are read.
        self.link()
        learner = LearnerProfile.objects.create(full_name='Synthetic parity',email=uuid4().hex+'@example.invalid',lifecycle_status='active')
        from learner_api.models import LearnerQuizAnswer, LearnerQuizChosenAnswer, LearnerQuizCorrectAnswer
        from .models import QuizQuestion, QuizAnswer
        question = QuizQuestion.objects.create(quiz=self.quiz,question_text='Retain historical text',question_type='multiple_choice')
        answer = QuizAnswer.objects.create(question=question,answer_text='Saved choice',is_correct=True)
        progress = LearnerProgressEntry.objects.create(learner=learner,entry_order=1,kind='quiz',
            quiz_ref=str(self.quiz.pk),attempt=1,grade=1,passed=True,time_tracking_session_ref=uuid4().hex)
        response = LearnerQuizAnswer.objects.create(progress=progress,position=0,question_ref=question.pk,
            earned=1,is_correct=True,result_snapshot={'questionText':'Retain historical text','answerOptions':[{'id':answer.pk,'text':'Saved choice'}]})
        LearnerQuizChosenAnswer.objects.create(quiz_answer=response,position=0,answer_ref=answer.pk)
        LearnerQuizCorrectAnswer.objects.create(quiz_answer=response,position=0,answer_ref=answer.pk)
        execute('INSERT INTO "Learner".learner_free_courses VALUES(%s,%s)',[learner.pk,self.course])
        with patch('learner_api.free_course_ksbs.project_configured_evidence'):
            free_course_attempts.save(learner.pk,self.course,self.component,str(uuid4()),
                {'id':self.quiz.pk,'title':'Historical definition','questions':[]}, {},
                {'grade':100,'passed':True,'breakdown':[]})
        with transaction.atomic():
            execute('DROP TABLE curriculum.quiz_free_component_links')
            before = self._parity_snapshot()
            self.assertGreater(before['Learner.learner_progress_entries']['rows'],0)
            self.assertGreater(before['Learner.learner_quiz_answers']['rows'],0)
            self.assertGreater(before['Learner.learner_quiz_chosen_answers']['rows'],0)
            self.assertGreater(before['Learner.learner_quiz_correct_answers']['rows'],0)
            self.assertGreater(before['Learner.subject_activity_attempts']['rows'],0)
            self.assertGreater(before['Learner.learner_free_course_progress']['rows'],0)
            with connection.schema_editor() as editor:
                import_module('quiz_api.migrations.0008_free_component_placements').install(None,editor)
            self.assertEqual(before,self._parity_snapshot())
            with connection.cursor() as cursor:
                self.assertEqual(relationship_errors(cursor),[])
            # Old JSON compatibility read survives a code-only rollback while
            # the additive table stays. This does NOT prove old authoring works.
            self.assertEqual(execute("SELECT settings_json->>'linkedQuizId' FROM curriculum.free_programme_components WHERE id=%s",[self.component]),[(str(self.quiz.pk),)])
            self.assertEqual(before,self._parity_snapshot())
            print('0008 synthetic parity: all 12 retained relations count+SHA256 unchanged; relationship difference=0',flush=True)
            print('0008 synthetic before/after: '+json.dumps({
                'before':before,'after':self._parity_snapshot()},sort_keys=True),flush=True)
            transaction.set_rollback(True)

    def test_readiness_failed_transaction_restores_pre_migration_state(self):
        migration = import_module('quiz_api.migrations.0008_free_component_placements')
        with transaction.atomic():
            execute('DROP TABLE curriculum.quiz_free_component_links')
            before = self._parity_snapshot()
            with self.assertRaisesRegex(RuntimeError,'injected failure'):
                with transaction.atomic():
                    with connection.schema_editor() as editor:
                        migration.install(None,editor)
                    raise RuntimeError('injected failure before commit')
            self.assertEqual(execute("SELECT to_regclass('curriculum.quiz_free_component_links')"),[(None,)])
            self.assertEqual(before,self._parity_snapshot())
            transaction.set_rollback(True)

    def test_readiness_existing_table_collision_preserves_all_data(self):
        from django.db import ProgrammingError
        self.link()
        before = self._parity_snapshot()
        placements = execute('SELECT * FROM curriculum.quiz_free_component_links ORDER BY quiz_id,component_id')
        with self.assertRaises(ProgrammingError), transaction.atomic():
            with connection.schema_editor() as editor:
                import_module('quiz_api.migrations.0008_free_component_placements').install(None,editor)
        self.assertEqual(before,self._parity_snapshot())
        self.assertEqual(placements,execute('SELECT * FROM curriculum.quiz_free_component_links ORDER BY quiz_id,component_id'))

    def test_readiness_django_reverse_is_explicitly_unavailable(self):
        migration = import_module('quiz_api.migrations.0008_free_component_placements')
        self.assertFalse(migration.Migration.operations[0].reversible)

    def test_reconciled_backfill_keeps_nonpublished_and_deleted_history(self):
        # Prepared regression only: do not run without isolated SQL authorization.
        from datetime import datetime, timezone
        from .migration_readiness import relationship_errors
        deleted = datetime(2026, 11, 1, tzinfo=timezone.utc)
        expected = []
        with transaction.atomic():
            for status, historical in [('published',False),('draft',False),('trash',False),('trash',True)]:
                quiz = QuizPackage.objects.create(title='Retained placement',status=status)
                week, component = uuid4().hex,uuid4().hex
                execute('INSERT INTO curriculum.free_course_weeks(id,course_id,deleted_at) VALUES(%s,%s,%s)',
                        [week,self.course,deleted if historical else None])
                execute('INSERT INTO curriculum.free_programme_components(id,free_module_id,settings_json,deleted_at) VALUES(%s,%s,%s::jsonb,%s)',
                        [component,week,json.dumps({'linkedQuizId':str(quiz.pk)}),deleted if historical else None])
                execute('INSERT INTO curriculum.quiz_component_links(quiz_id,component_id) VALUES(%s,%s)',[quiz.pk,component])
                expected.append((quiz.pk,component,deleted if historical else None))
            before = self._parity_snapshot()
            execute('DROP TABLE curriculum.quiz_free_component_links')
            with connection.schema_editor() as editor:
                import_module('quiz_api.migrations.0008_free_component_placements').install(None,editor)
            for quiz_id,component,unlinked_at in expected:
                self.assertEqual(execute('SELECT quiz_id,component_id,unlinked_at FROM curriculum.quiz_free_component_links WHERE component_id=%s',
                                         [component]),[(quiz_id,component,unlinked_at)])
            self.assertEqual(before,self._parity_snapshot())
            with connection.cursor() as cursor:
                self.assertEqual(relationship_errors(cursor),[])
            transaction.set_rollback(True)

    def test_readiness_parity_detects_equal_count_content_and_relationship_changes(self):
        from .migration_readiness import relationship_errors
        self.link()
        with transaction.atomic():
            # Rebuild the exact expected set, including previous synthetic cases.
            execute('DROP TABLE curriculum.quiz_free_component_links')
            with connection.schema_editor() as editor:
                import_module('quiz_api.migrations.0008_free_component_placements').install(None,editor)
            before = self._parity_snapshot()
            execute('UPDATE curriculum.quizzes SET title=%s WHERE id=%s',['Altered without changing count',self.quiz.pk])
            after = self._parity_snapshot()
            self.assertEqual(before['curriculum.quizzes']['rows'],after['curriculum.quizzes']['rows'])
            self.assertNotEqual(before['curriculum.quizzes']['sha256'],after['curriculum.quizzes']['sha256'])
            execute('UPDATE curriculum.quiz_free_component_links SET unlinked_at=now() WHERE component_id=%s',[self.component])
            with connection.cursor() as cursor:
                self.assertIn(('missing',self.quiz.pk,self.component,None),relationship_errors(cursor))
            transaction.set_rollback(True)

    def test_readiness_inventory_detects_scope_conflicts_and_orphan_links(self):
        from .migration_readiness import CHECKS, reference_inventory
        self.link()
        other_week, component = uuid4().hex,uuid4().hex
        execute('INSERT INTO curriculum.free_course_weeks(id,course_id) VALUES(%s,%s)',[other_week,self.course])
        execute('INSERT INTO curriculum.free_programme_components(id,free_module_id,settings_json) VALUES(%s,%s,%s::jsonb)',
                [component,other_week,json.dumps({'linkedQuizId':str(self.quiz.pk)})])
        execute('UPDATE curriculum.quizzes SET free_course_week_id=%s WHERE id=%s',[other_week,self.quiz.pk])
        with connection.cursor() as cursor:
            row = next(r for r in reference_inventory(cursor) if r['component_id']==self.component)
            self.assertTrue({'multiple_free_scopes','origin_conflict'} <= set(row['issues']))
        execute('UPDATE curriculum.quiz_course_links SET free_course_week_id=%s WHERE quiz_id=%s AND free_course_id IS NOT NULL',
                ['missing-week',self.quiz.pk])
        with connection.cursor() as cursor:
            cursor.execute((CHECKS/'0008_schema.sql').read_text(encoding='utf-8'))
            cursor.execute((CHECKS/'0008_course_links.sql').read_text(encoding='utf-8'))
            row = next(r for r in cursor.fetchall() if r[1]==self.quiz.pk)
        self.assertTrue({'missing_free_week','week_course_conflict','no_matching_component','origin_conflict'} <= set(row[-1]))

    def test_migration_backfills_only_resolved_refs_without_rewriting_source(self):
        # The whole DDL experiment rolls back inside the verified disposable DB.
        with transaction.atomic():
            execute('DROP TABLE curriculum.quiz_free_component_links')
            execute('UPDATE curriculum.free_programme_components SET settings_json=%s::jsonb WHERE id=%s',
                    [json.dumps({'linkedQuizId':str(self.quiz.pk),'retained':True}),self.component])
            unresolved = uuid4().hex
            execute('INSERT INTO curriculum.free_programme_components(id,free_module_id,settings_json) VALUES(%s,%s,%s::jsonb)',
                    [unresolved,self.week,json.dumps({'linkedQuizId':'missing-historical-quiz'})])
            before = execute('SELECT id,settings_json FROM curriculum.free_programme_components ORDER BY id')
            with connection.schema_editor() as editor:
                import_module('quiz_api.migrations.0008_free_component_placements').install(None,editor)
            self.assertEqual(execute('SELECT id,settings_json FROM curriculum.free_programme_components ORDER BY id'),before)
            self.assertEqual(execute('SELECT quiz_id FROM curriculum.quiz_free_component_links WHERE component_id=%s',[self.component]),[(self.quiz.pk,)])
            self.assertEqual(execute('SELECT quiz_id FROM curriculum.quiz_free_component_links WHERE component_id=%s',[unresolved]),[])
            transaction.set_rollback(True)

    @override_settings(FREE_COURSE_AUTHORING_WRITE_MODE='canonical')
    def test_authoring_use_case_links_existing_identity_without_copying_definition(self):
        count = QuizPackage.objects.count()
        revision = 'fcv1:' + 'a' * 64
        result = workflow.create_quiz({'expectedRevision':revision,'freeCourseWeekId':self.week,
            'componentId':self.component,'quizId':self.quiz.pk}, self.course, storage=storage,
            document=lambda _: {'revision':revision}, preview=lambda quiz:{'id':quiz.pk},
            reply=lambda value,**kwargs:(value,kwargs))
        self.assertEqual(result[0]['quiz']['id'],self.quiz.pk)
        self.assertEqual(result[1]['status'],200)
        self.assertEqual(QuizPackage.objects.count(),count)
        with self.assertRaises(MutationError):
            workflow.create_quiz({'expectedRevision':revision,'freeCourseWeekId':self.week,
                'componentId':self.component,'quizId':self.quiz.pk},self.course,storage=storage,
                document=lambda _: {'revision':revision},preview=lambda quiz:{'id':quiz.pk},reply=lambda value,**kwargs:value)

    def test_free_attempts_retry_history_and_programme_progress_are_independent(self):
        learner = LearnerProfile.objects.create(full_name='Synthetic learner', email=uuid4().hex+'@example.invalid', lifecycle_status='active')
        execute('INSERT INTO "Learner".learner_free_courses VALUES(%s,%s)',[learner.pk,self.course])
        self.link()
        before = list(LearnerProgressEntry.objects.order_by('pk').values())
        definition = {'id':self.quiz.pk,'title':'Original','questions':[{'id':1,'text':'Original question'}]}
        first_id, second_id = str(uuid4()), str(uuid4())
        with patch('learner_api.free_course_ksbs.project_configured_evidence'):
            first = free_course_attempts.save(learner.pk,self.course,self.component,first_id,
                definition,{'1':10},{'grade':100,'passed':True,'breakdown':[]})
            definition['title'] = 'Edited'
            replay = free_course_attempts.save(learner.pk,self.course,self.component,first_id,
                definition,{'1':10},{'grade':0,'passed':False,'breakdown':[]})
            self.assertEqual(replay,first)
            free_course_attempts.save(learner.pk,self.course,self.component,second_id,
                definition,{'1':11},{'grade':0,'passed':False,'breakdown':[]})
        self.assertEqual(len(free_course_attempts.history(learner.pk,self.component)),2)
        saved = execute('SELECT definition FROM "Learner".subject_activity_attempts WHERE id=%s',[first_id])[0][0]
        saved = json.loads(saved) if isinstance(saved,str) else saved
        self.assertEqual(saved['quiz']['title'],'Original')
        self.assertTrue(LearnerFreeCourseProgress.objects.get(learner_id=learner.pk,component_ref=self.component).is_completed)
        self.assertEqual(list(LearnerProgressEntry.objects.order_by('pk').values()),before)
        with self.assertRaises(ValueError):
            free_course_attempts.save(learner.pk,self.course,self.component,first_id,
                definition,{'1':11},{'grade':0,'passed':False})


class MainComponentLinkSyncTests(unittest.TestCase):
    """The writer keeps quiz_component_links in step with settings.linkedQuizId."""

    def setUp(self):
        from curriculum_api.catalogue.infrastructure import quiz_component_links
        self.sync = quiz_component_links.sync_component_quiz_links
        self.component = 'COMP-' + uuid4().hex
        self.quiz = QuizPackage.objects.create(title='Main link quiz', week_id='W', status='published')
        self.other = QuizPackage.objects.create(title='Other main link quiz', week_id='W', status='published')
        execute('INSERT INTO curriculum.components(id,module_catalogue_id,type) VALUES(%s,%s,%s)',
                [self.component, 'MAIN-MODULE', 'quiz'])
        self.addCleanup(execute, 'DELETE FROM curriculum.quiz_component_links WHERE component_id=%s', [self.component])
        self.addCleanup(execute, 'DELETE FROM curriculum.components WHERE id=%s', [self.component])

    def rows(self, component=None):
        return execute('SELECT quiz_id FROM curriculum.quiz_component_links WHERE component_id=%s ORDER BY quiz_id',
                       [component or self.component])

    def payload(self, value, component=None):
        return {'id': component or self.component, 'settings_json': json.dumps({'linkedQuizId': value})}

    def test_link_is_written_once_even_when_saved_repeatedly(self):
        for _ in range(3):
            self.sync([self.payload(str(self.quiz.pk))])
        self.assertEqual(self.rows(), [(self.quiz.pk,)])

    def test_relinking_replaces_the_previous_quiz(self):
        self.sync([self.payload(str(self.quiz.pk))])
        self.sync([self.payload(str(self.other.pk))])
        self.assertEqual(self.rows(), [(self.other.pk,)])

    def test_explicit_clear_unlinks_but_keeps_the_quiz(self):
        self.sync([self.payload(str(self.quiz.pk))])
        self.sync([self.payload('')])
        self.assertEqual(self.rows(), [])
        self.assertTrue(QuizPackage.objects.filter(pk=self.quiz.pk).exists())

    def test_absent_key_or_malformed_value_leaves_the_table_alone(self):
        self.sync([self.payload(str(self.quiz.pk))])
        self.sync([{'id': self.component, 'settings_json': json.dumps({'other': 1})}])
        self.sync([{'id': self.component}])
        self.sync([self.payload('not-a-number')])
        self.assertEqual(self.rows(), [(self.quiz.pk,)])

    def test_unknown_quiz_is_not_linked_and_does_not_unlink_the_current_one(self):
        self.sync([self.payload(str(self.quiz.pk))])
        self.sync([self.payload('999999999')])
        self.assertEqual(self.rows(), [(self.quiz.pk,)])

    def test_free_course_component_is_never_written_to_the_main_table(self):
        free = 'FREECOMP-' + uuid4().hex
        self.sync([self.payload(str(self.quiz.pk), component=free)])
        self.assertEqual(self.rows(free), [])

