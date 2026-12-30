"""Synthetic PostgreSQL equivalence against the retained collection implementation."""
import json
import unittest
from unittest.mock import patch
from django.db import connection
from django.test import RequestFactory
from django.core.cache import cache
from curriculum_api.catalogue.api.content_command_composition import curriculum_component_collection
from curriculum_api.catalogue.infrastructure import component_collection as selected
from curriculum_api.catalogue.api import component_collection_http as collection_http


class ComponentCollectionPostgres(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with connection.cursor() as cur:
            cur.execute('select host(inet_server_addr()),current_database()')
            host, name = cur.fetchone()
            if host != '127.0.0.1' or not name.startswith('test_lms_gate_code02_perf02'):
                raise AssertionError('Disposable fixture database required')
            # Exercise the retained NULLS FIRST historical ordering contract.
            cur.execute('ALTER TABLE curriculum.components ALTER COLUMN updated_at DROP NOT NULL')
            cur.execute("INSERT INTO curriculum.programmes(programme_id,name) VALUES ('PERF-P','Synthetic programme')")
            cur.execute("INSERT INTO curriculum.modules(module_catalogue_id,programme_id,title,status) VALUES ('PERF-M','PERF-P','Synthetic module','active')")
            cur.execute("INSERT INTO curriculum.weeks(id,module_catalogue_id,week_number,title,status) VALUES ('PERF-W','PERF-M',1,'Synthetic week','active')")
            for i, (kind, status, settings) in enumerate([
                ('reading','active',{'readingContent':'<p>Long body</p>','completionRule':'view'}),
                ('live_session','active',{'sessionDate':'2026-12-14','durationMinutes':60,'transcript':'text',
                                        'legacySettings':{'displayType':'Live Session','teamsOccurrenceId':'synthetic-occurrence','readingContent':'legacy body'}}),
                ('reading','active',{'readingContent':'','videoUrl':'v'}),
                ('reading','inactive',{'readingContent':'archived'}),
                ('workplace_evidence','active',{'readingContent':'retired'}),
                ('video','active',{'videoUrl':'v','transcript':['x']}),
                ('reading','active',json.dumps({'readingContent':'encoded object'})),
                ('reading','active',{'readingContent':None,'unknownSetting':False}),
            ]):
                cur.execute('''INSERT INTO curriculum.components
                    (id,module_catalogue_id,week_id,type,title,status,display_order,updated_at,settings_json,description)
                    VALUES (%s,'PERF-M','PERF-W',%s,'Synthetic component',%s,%s,%s,%s::jsonb,'Description retained')''',
                    [f'PERF-C{i}',kind,status,i%2,None if i<2 else '2026-12-01T00:00:00Z',json.dumps(settings)])
            cur.execute("""INSERT INTO curriculum.ksb_standard_definitions
                (id,standard_ref,standard_version,ksb_code,ksb_type,ksb_description)
                VALUES (901,'PERF-ST','1.0','K1','knowledge','Synthetic KSB')""")
            cur.execute("""INSERT INTO curriculum.ksb_component_mappings
                (id,component_id,standard_ksb_id) VALUES ('PERF-MAP','PERF-C0',901)""")

    def read(self, query, legacy=False):
        request = RequestFactory().get('/curriculum_api/curriculum/components/', query)
        if legacy:
            with patch.object(collection_http, 'optimized_collection_response', return_value=None):
                response = curriculum_component_collection(request)
        else:
            response = curriculum_component_collection(request)
        self.assertEqual(response.status_code, 200)
        return json.loads(response.content)

    def test_full_compact_and_scoped_page_equivalence(self):
        for scope in ({}, {'module_catalogue_ids':'PERF-M'}):
            for projection in ({}, {'omit':'content'}, {'fields':'programme'}):
                for window in ({'page':'1','pageSize':'2'}, {'page':'2','page_size':'2'}, {'page':'99'}, {'page':'-1','page_size':'bad'}):
                    query = {**scope,**projection,**window}
                    with self.subTest(query=query):
                        self.assertEqual(self.read(query), self.read(query, legacy=True))

    def test_unpaginated_projection_and_empty_settings_equivalence(self):
        for query in ({'omit':'content'}, {'fields':'programme'}):
            with self.subTest(query=query):
                self.assertEqual(self.read(query), self.read(query, legacy=True))

    def test_scoped_type_filter_and_parameterized_hostile_module(self):
        for query in (
            {'module_catalogue_ids':'PERF-M','types':'live-session','page':'1','fields':'programme'},
            {'module_catalogue_ids':"PERF-M'); DELETE FROM curriculum.components;--",'page':'1'},
        ):
            self.assertEqual(self.read(query), self.read(query, legacy=True))

    def test_page_hydrates_only_selected_records(self):
        with patch.object(selected, 'hydrated_rows', wraps=selected.hydrated_rows) as hydrate:
            result = self.read({'page':'2','pageSize':'2','omit':'content'})
        self.assertEqual(len(hydrate.call_args.args[0]),2)
        self.assertEqual(len(result['results']),2)
        self.assertEqual(result['count'],6)
        self.assertTrue(result['hasNext'])

    def test_full_editor_read_is_not_intercepted(self):
        request = RequestFactory().get('/x')
        self.assertIsNone(collection_http.optimized_collection_response(request))
        self.assertIsNone(collection_http.optimized_collection_response(RequestFactory().post('/x', {})))
