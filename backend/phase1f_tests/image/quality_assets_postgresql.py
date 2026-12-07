"""Only loaded by the established disposable, externally isolated Docker runner."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import unittest
from unittest.mock import patch

from django.conf import settings
from django.db import connection, transaction
from django.test import RequestFactory
from curriculum_api import quality, programme_audit, versioning
from curriculum_api.reporting.tests.test_quality_assets_boundary_no_db import original_quality_assets, FrozenDateTime


@contextmanager
def disposable_audit_schema():
    assert connection.vendor == 'postgresql'
    assert all(db['HOST'] == '127.0.0.1' and db['NAME'] == 'phase1f' for db in settings.DATABASES.values())
    with transaction.atomic():
        try:
            with connection.cursor() as cursor:
                cursor.execute('CREATE SCHEMA phase1f_audit')
            yield
        finally:
            transaction.set_rollback(True)


class QualityAssetsPostgreSQL(unittest.TestCase):
    def test_normalized_asset_endpoint_does_not_require_shared_assets_relation(self):
        definitions = {'synthetic': {'table': 'material', 'name': 'Synthetic material', 'programme': 'P'}}
        with disposable_audit_schema(), \
             patch.object(programme_audit, 'PROGRAMME_AUDIT_SCHEMA', 'phase1f_audit'), \
             patch.object(programme_audit, 'UI_MATERIAL_TABLES', definitions):
            columns = []
            for column in programme_audit.ASSET_COLUMNS:
                kind = ('jsonb' if column in programme_audit.JSON_COLUMNS else
                        'numeric' if column in {'expected_otjh', 'duration_minutes', 'week_number', 'points'} else 'text')
                columns.append(connection.ops.quote_name(column) + ' ' + kind)
            with connection.cursor() as cursor:
                cursor.execute('CREATE TABLE phase1f_audit.material (' + ', '.join(columns) + ')')
                cursor.execute('''INSERT INTO phase1f_audit.material
                    (id,programme_id,module_catalogue_id,module_title,week_id,week_number,week_title,
                     component_id,component_type,content_kind,title,expected_otjh,settings)
                    VALUES ('A','P','M','Synthetic module','W',1,'Week 1',
                            'A','reading','reading','Synthetic reading',2.5,'{}')''')
                cursor.execute("SELECT to_regclass('phase1f_audit.assets')")
                self.assertIsNone(cursor.fetchone()[0])
            response = programme_audit.programme_audit_assets(
                RequestFactory().get('/?kind=reading'), 'P',
            )
            payload = json.loads(response.content)
            self.assertEqual(response.status_code, 200)
            self.assertEqual((payload['programmeId'], payload['count']), ('P', 1))
            self.assertEqual(payload['results'][0]['id'], 'A')
            self.assertEqual(payload['results'][0]['expected_otjh'], 2.5)

    def test_free_programme_endpoint_projects_otjh_without_course_total_column(self):
        from curriculum_api import schema_gate
        from curriculum_api.catalogue.api import free_course_composition
        from curriculum_api.catalogue.infrastructure import free_course_rows
        from curriculum_api import legacy_free_course_adoption

        with disposable_audit_schema(), \
             patch.object(schema_gate, 'CURRICULUM_SCHEMA', 'phase1f_audit'), \
             patch.object(legacy_free_course_adoption, 'adopted_courses', return_value={}):
            schema_gate.reset_verification_cache()
            with connection.cursor() as cursor:
                cursor.execute('''CREATE TABLE phase1f_audit.free_courses (
                    id text primary key, course_name text, description text, display_order integer,
                    component_count integer, created_at timestamp, updated_at timestamp,
                    cover_image_url text, week_count integer, course_type text, is_for_sale boolean,
                    price numeric, currency text, status text)''')
                cursor.execute('''CREATE TABLE phase1f_audit.free_course_weeks (
                    id text primary key, course_id text, display_order integer, component_count integer,
                    total_otjh numeric, created_at timestamp, updated_at timestamp, week_number integer,
                    title text, summary text, learning_outcomes jsonb, status text,
                    holiday_note_enabled boolean, holiday_note text,
                    legacy_copied_from_week_id text, deleted_at timestamp)''')
                cursor.execute('''CREATE TABLE phase1f_audit.free_programme_components (
                    id text primary key, free_module_id text, programme_id text, type text, title text,
                    description text, expected_otjh numeric, points integer, reflection_required boolean,
                    workplace_evidence_required boolean, tutor_validation_required boolean,
                    display_order integer, settings_json jsonb, created_at timestamp,
                    updated_at timestamp, deleted_at timestamp)''')
                cursor.execute('''CREATE TABLE curriculum.quiz_free_component_links (
                    quiz_id text, component_id text, linked_at timestamp,
                    unlinked_at timestamp)''')
                cursor.execute("INSERT INTO phase1f_audit.free_courses (id,course_name,display_order,status) VALUES ('FC','Course',0,'active')")
                cursor.execute("INSERT INTO phase1f_audit.free_course_weeks (id,course_id,display_order,total_otjh,week_number,title,status,deleted_at) VALUES ('FW','FC',0,2.50,1,'Week 1','active',NULL)")
                cursor.execute("INSERT INTO phase1f_audit.free_programme_components (id,free_module_id,programme_id,type,title,expected_otjh,display_order,settings_json,deleted_at) VALUES ('C','FW','FREE-COURSES','reading','Read',2.50,0,'{}',NULL)")
            rows = free_course_rows.fetch_many([
                ('free_courses', '', [], 'display_order, course_name, id', None),
                ('free_course_weeks', '', [], 'display_order, week_number, id', None),
                ('free_programme_components', 'programme_id = %s', ['FREE-COURSES'],
                 'display_order, title, id', None),
            ])
            self.assertEqual(rows[0][0]['total_otjh'], 2.5, 'derived course aggregate')
            response_rows = free_course_composition.get_free_programme_modules_payload('FREE-COURSES')
            self.assertEqual(len(response_rows), 1)
            self.assertEqual(response_rows[0]['totalOtjh'], 2.5, 'endpoint week aggregate')
            self.assertEqual(response_rows[0]['components'][0]['id'], 'C')
            schema_gate.reset_verification_cache()

    def test_revision_readers_and_history_http_real_sql_parity(self):
        from curriculum_api.reporting.infrastructure import history_reads
        with disposable_audit_schema(), \
             patch.object(versioning, 'qualified', side_effect=lambda table: 'phase1f_audit.' + table), \
             patch.object(versioning, 'history_available', return_value=True), \
             patch.object(quality, 'datetime', FrozenDateTime):
            with connection.cursor() as cursor:
                cursor.execute('''CREATE TABLE phase1f_audit.record_revisions (
                    id integer primary key, entity_type text, entity_id text, revision_no integer,
                    action text, module_catalogue_id text, parent_id text, title text,
                    version_label text, content_status text, changed_fields jsonb, snapshot jsonb,
                    actor_name text, actor_email text, reason text, created_at timestamp)''')
                cursor.execute('''CREATE TABLE phase1f_audit.record_versions (
                    id integer primary key, entity_type text, entity_id text, version_label text,
                    revision_id integer, content_status text, note text, actor_name text,
                    actor_email text, created_at timestamp)''')
                for ident, number, title in ((1, 1, 'Before'), (2, 2, 'After')):
                    cursor.execute('''INSERT INTO phase1f_audit.record_revisions
                        VALUES (%s,'module','M',%s,'updated','M','','Synthetic','','published',
                                '[]',%s,'Synthetic staff','synthetic@example.test','manual','2026-11-20')''',
                        [ident, number, json.dumps({'title': title, versioning.CONTEXT_KEY: {'programme_id': 'P'}})])
                cursor.execute("INSERT INTO phase1f_audit.record_versions VALUES (1,'module','M','v1',2,'published','note','Synthetic staff','synthetic@example.test','2026-11-20')")
            request = RequestFactory().get('/?snapshot=1')
            with original_quality_assets():
                expected_latest = quality.latest_revision_by_entity([('module', 'M')])
                expected_named = quality.named_version_counts([('module', 'M')])
                expected_history = quality.curriculum_quality_record_history(request, 'module', 'M')
                expected_versions = quality.curriculum_quality_versions(RequestFactory().get('/?module=M'))
            with patch.object(history_reads, 'latest_revision_by_entity', wraps=history_reads.latest_revision_by_entity) as owner:
                actual_latest = quality.latest_revision_by_entity([('module', 'M')])
            owner.assert_called_once()
            self.assertEqual(actual_latest, expected_latest)
            self.assertEqual(actual_latest[('module', 'M')]['revision_no'], 2)
            self.assertEqual(quality.named_version_counts([('module', 'M')]), expected_named)
            actual_history = quality.curriculum_quality_record_history(request, 'module', 'M')
            self.assertEqual(actual_history.content, expected_history.content)
            self.assertEqual(json.loads(actual_history.content)['snapshot']['content']['title'], 'Before')
            self.assertEqual(quality.curriculum_quality_versions(RequestFactory().get('/?module=M')).content, expected_versions.content)
            clause, params = quality._scope_clause('programme', 'P')
            with connection.cursor() as cursor:
                cursor.execute('SELECT count(*) FROM phase1f_audit.record_revisions WHERE ' + clause, params)
                self.assertEqual(cursor.fetchone()[0], 2)
                cursor.execute('SELECT count(*) FROM phase1f_audit.record_versions')
                self.assertEqual(cursor.fetchone()[0], 1)

    def test_asset_material_reads_order_counts_and_http_real_sql_parity(self):
        from curriculum_api.catalogue.infrastructure import audit_asset_reads
        definitions = {'synthetic': {'table': 'material', 'name': 'Synthetic material', 'programme': 'P'}}
        with disposable_audit_schema(), \
             patch.object(programme_audit, 'PROGRAMME_AUDIT_SCHEMA', 'phase1f_audit'), \
             patch.object(programme_audit, 'UI_MATERIAL_TABLES', definitions):
            columns = []
            for column in programme_audit.ASSET_COLUMNS:
                kind = ('jsonb' if column in programme_audit.JSON_COLUMNS else
                        'numeric' if column in {'expected_otjh', 'duration_minutes', 'week_number', 'points'} else 'text')
                columns.append(connection.ops.quote_name(column) + ' ' + kind)
            with connection.cursor() as cursor:
                cursor.execute('CREATE TABLE phase1f_audit.assets (' + ', '.join(columns) + ')')
                cursor.execute('CREATE TABLE phase1f_audit.material (LIKE phase1f_audit.assets)')
                for table in ('assets', 'material'):
                    for ident, kind, minutes, hours in (('B', 'audio', 15, None), ('A', 'reading', 10, 2)):
                        cursor.execute(f'''INSERT INTO phase1f_audit.{table}
                            (id,programme_id,module_catalogue_id,module_title,week_id,week_number,week_title,
                             component_id,component_type,content_kind,title,duration_minutes,expected_otjh,settings)
                            VALUES (%s,'P','M','Synthetic module','W',1,'Week 1',%s,%s,%s,%s,%s,%s,'{{}}')''',
                            [ident, ident, kind, kind, ident, minutes, hours])
            request = RequestFactory().get('/')
            with original_quality_assets():
                expected = programme_audit.fetch_assets('P')
                material = programme_audit.fetch_ui_material('synthetic', include_results=True)
                expected_response = programme_audit.programme_audit_material(request, 'synthetic')
            with patch.object(audit_asset_reads, 'fetch_assets', wraps=audit_asset_reads.fetch_assets) as owner:
                actual = programme_audit.fetch_assets('P')
            owner.assert_called_once()
            self.assertEqual(actual, expected)
            self.assertEqual([row['id'] for row in actual], ['A', 'B'])
            self.assertEqual(programme_audit.fetch_ui_material('synthetic', include_results=True), material)
            self.assertEqual(material['count'], 2)
            self.assertEqual(material['expectedMinutes'], 135)
            self.assertEqual(programme_audit.programme_audit_material(request, 'synthetic').content, expected_response.content)
            self.assertEqual(programme_audit.fetch_assets('missing'), [])
            with connection.cursor() as cursor:
                cursor.execute('SELECT count(*) FROM phase1f_audit.assets')
                self.assertEqual(cursor.fetchone()[0], 2)
