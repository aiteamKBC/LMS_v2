"""Compare quiz component SQL on a fresh verified loopback PostgreSQL cluster.

No LMS database, migrations or learner records are used. The production SQL
builder executes with and without the optimization against synthetic rows.
"""
import ast
import json
from pathlib import Path
import sys
import textwrap
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(config):
    import psycopg
    from curriculum_api.canonical_read_sql import component_ksb_mappings_sql
    from curriculum_api.week_visibility import visible_child_sql, visible_week_sql
    from learner_api.point_structure import POINT_SETTINGS_SQL, point_projection
    from learner_api.audio_alternative import AUDIO_ALTERNATIVE_SETTINGS_SQL, audio_alternative_projection
    from learner_api.linked_recordings import LINKED_RECORDING_SETTINGS_SQL

    path = Path(__file__).resolve().parents[1] / 'learner_api/learner_detail.py'
    source = path.read_text(encoding='utf8')
    begin = source.index('            omitted_settings = ')
    end = source.index('            # Cached per module', begin)
    fragment = compile(ast.parse(textwrap.dedent(source[begin:end])), str(path), 'exec')

    def statement(batched, *, exact=True, weeks=False, vendor='postgresql'):
        scope = dict(compact=True, identities_only=False, week_ids=None,
            compact_content=False, monthly_content=False, include_presentation=True,
            expected_otjh=True, catalogue_facts=False, schedule_metadata=False,
            resolved_metadata=None, batch_ksb_mappings=batched,
            plan_owned_only=exact, connections={'enrolment': SimpleNamespace(vendor=vendor)},
            read_sql=lambda sql, connection: sql,
            component_ksb_mappings_sql=component_ksb_mappings_sql,
            visible_child_sql=visible_child_sql, visible_week_sql=visible_week_sql,
            POINT_SETTINGS_SQL=POINT_SETTINGS_SQL,
            AUDIO_ALTERNATIVE_SETTINGS_SQL=AUDIO_ALTERNATIVE_SETTINGS_SQL,
            LINKED_RECORDING_SETTINGS_SQL=LINKED_RECORDING_SETTINGS_SQL)
        exec(fragment, scope)
        return scope['component_sql'](weeks, exact)

    pure = {'json': json, '_s': lambda value: '' if value is None else str(value).strip(), 'standard_ksb_join_sql': __import__('curriculum_api.canonical_read_sql', fromlist=['standard_ksb_join_sql']).standard_ksb_join_sql}
    nodes = [node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name in {'_component_ksb_items', '_normalise_weight_class', '_quiz_component_ksbs'}]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), pure)

    def projected_row(row):
        # Compare every retained setting plus the canonical display metadata.
        # Internal fallback copies are not response fields; the optimized SQL
        # leaves their decoding to the same Python readers used by the mapper.
        settings = row[6] if isinstance(row[6], dict) else {}
        raw = {key: value for key, value in settings.items()
               if key not in {'pointNumber', 'alternativeYouTubeUrl', '_pointLegacySettings',
                              '_audioAlternativeLegacy', 'linkedLiveSessionComponentId',
                              'linkedLiveSessionModuleId', 'componentFiles', 'shortDescription',
                              'completionRule', 'learningBrief', 'contentStatus', 'listeningFocus'}}
        raw.update(point_projection(settings))
        raw.update(audio_alternative_projection(settings, 'podcast', '/assigned.mp3'))
        for key in ('linkedLiveSessionComponentId', 'linkedLiveSessionModuleId'):
            raw[key] = settings.get(key)
        return row[:6] + (raw,) + row[7:9] + row[10:]

    with psycopg.connect(**config, autocommit=True) as db:
        db.execute('''CREATE SCHEMA curriculum;
            CREATE TABLE curriculum.components (
                id text PRIMARY KEY, week_id text, module_catalogue_id text,
                type text, title text, description text, settings_json jsonb,
                live_sessions_link text, display_order integer, reflection_required boolean,
                "Reflection_Question" text, tutor_validation_required boolean,
                expected_otjh numeric, status text);
            CREATE TABLE curriculum.ksb_component_mappings (
                id integer, component_id text, standard_ksb_id integer, status text,
                classification text, weight numeric, weight_class text, source_type text, source_id text);
            CREATE TABLE curriculum.ksb_standard_definitions (
                id integer, ksb_code text, standard_ref text, standard_version text, ksb_description text);
            INSERT INTO curriculum.ksb_standard_definitions VALUES (1,'K1','S1','1.0','Knowledge');
            INSERT INTO curriculum.ksb_component_mappings VALUES (1,'C0',1,'active','main',100,NULL,NULL,NULL);
        ''')
        values = [None, {}, {'linkedQuizId': None}, {'linkedQuizId': 42},
            {'legacySettings': json.dumps({'pointNumber': 1, 'alternativeYouTubeUrl': 'https://youtu.be/abcdefghijk'})},
            {'readingContent': '<p>&nbsp; </p>', 'transcript': 'unneeded' * 10000},
            {'readingContent': '<p>Assigned content</p>', 'reflectionPrompt': 'Reflect'},
            {'pointNumber': 0, 'legacySettings': {'pointNumber': 4}},
            [], 'legacy string', {'linkedQuizId': '', 'audioUrl': '/assigned.mp3'},
            {'legacySettings': '{malformed', '_pointLegacySettings': {'pointNumber': 8}},
            {'legacySettings': json.dumps(json.dumps({'pointNumber': 3})),
             '_audioAlternativeLegacy': {'alternativeYouTubeUrl': 'https://youtu.be/abcdefghijk'}},
            {'pointNumber': None, 'legacySettings': {'pointNumber': 5, 'uploadSource': 'upload'},
             'linkedLiveSessionComponentId': 'LIVE', 'linkedLiveSessionModuleId': 'M1'},
            {'componentFiles': [{'url': '/unused-list.pdf'}], 'resourceUrl': '/assigned.pdf',
             'fileName': 'Assigned document', 'downloadAllowed': True,
             'shortDescription': 'Author preview', 'completionRule': 'Author rule',
             'learningBrief': 'Author guidance', 'contentStatus': 'draft', 'listeningFocus': 'Author notes'}]
        for i, value in enumerate(values):
            db.execute('INSERT INTO curriculum.components VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s,%s)',
                [f'C{i}', 'W1', 'M1', 'quiz' if i < 4 else 'reading', f'Title {i}', 'Description',
                 json.dumps(value), '', i, True, 'Original question', False, .5, 'active'])
        db.execute("INSERT INTO curriculum.components(id,module_catalogue_id,status) VALUES ('INACTIVE','M1','inactive'),('FOREIGN','M2','active')")

        class QuizProjectionParity(unittest.TestCase):
            def test_exact_assigned_rows_and_all_columns_are_identical(self):
                ids = [f'C{i}' for i in range(len(values))] + ['INACTIVE']
                before = db.execute(statement(False), [ids]).fetchall()
                after = db.execute(statement(True), [ids]).fetchall()
                with db.cursor() as cursor:
                    mappings = pure['_quiz_component_ksbs'](cursor, ids)
                self.assertEqual(list(map(projected_row, after)), list(map(projected_row, before)))
                self.assertEqual(mappings, {row[0]: items for row in before if (items := pure['_component_ksb_items'](row[9]))})
                self.assertEqual([row[0] for row in after], ids[:-1])
                self.assertEqual(mappings['C0'][0]['code'], 'K1')

            def test_module_and_week_filters_and_order_are_identical(self):
                for filtered, params in [(False, [['M1']]), (True, [['M1'], ['W1']])]:
                    with self.subTest(week_filter=filtered):
                        before = db.execute(statement(False, exact=False, weeks=filtered), params).fetchall()
                        after = db.execute(statement(True, exact=False, weeks=filtered), params).fetchall()
                        self.assertEqual(list(map(projected_row, after)), list(map(projected_row, before)))
                        self.assertNotIn('FOREIGN', [row[0] for row in after])

            def test_empty_assignment_and_missing_identity_return_nothing(self):
                for ids in ([], ['MISSING']):
                    self.assertEqual(db.execute(statement(True), [ids]).fetchall(), [])

            def test_duplicate_codes_and_null_fields_keep_original_normalization(self):
                db.execute("INSERT INTO curriculum.ksb_standard_definitions VALUES (2,'k1','S1','2.0',NULL),(3,E'\\t','S1','1.0','Blank')")
                db.execute("INSERT INTO curriculum.ksb_component_mappings VALUES (2,'C0',2,'active',NULL,NULL,NULL,NULL,NULL),(3,'C1',3,'active',NULL,0,NULL,NULL,NULL),(4,'C2',1,'inactive','main',90,NULL,NULL,NULL)")
                with db.cursor() as cursor:
                    mappings = pure['_quiz_component_ksbs'](cursor, ['C0','C1','C2'])
                before = db.execute(statement(False), [['C0','C1','C2']]).fetchall()
                self.assertEqual(mappings, {row[0]: items for row in before if (items := pure['_component_ksb_items'](row[9]))})
                self.assertNotIn('C1', mappings)
                self.assertNotIn('C2', mappings)

        return unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(QuizProjectionParity)).wasSuccessful()


if __name__ == '__main__':
    from scripts import test_source_activity_ksbs_postgres as isolated
    isolated.run = run
    raise SystemExit(isolated.main())
