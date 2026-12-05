"""Current synthetic storage for StudyWeeks; only the isolated runner may create it.

Reuse existing authoring/meeting CREATE definitions and the verified 3C.4
calendar fixture. Collecting SQL is in-memory: legacy ALTER statements are
never executed. Removed calendar JSON and denormalized identity columns are
not recreated. This fixture does not replace scheduling or persistence logic.
"""
import ast
import inspect
import json
import re
import sys
from types import SimpleNamespace
from pathlib import Path
import unittest
from unittest.mock import patch

from django.core.cache import cache
from django.db import connection, connections
from django.test import Client, override_settings
from django.urls import include, path
from curriculum_api import views
from curriculum_api.tests import CurriculumPersistenceFixtures
from curriculum_api.catalogue.tests import country_calendar_sync_fixture

def study_routes():
    # Evaluate the exact reviewed route expressions, including production auth
    # and tracked_save wrappers, without importing unrelated endpoint modules.
    from curriculum_api.video_imports import tracked_save
    from curriculum_api.teams_endpoint_guard import teams_staff_required
    from curriculum_api.teams_create_guard import teams_meeting_collection
    routes = {
        'curriculum/programmes/tree/', 'curriculum/groups/<str:identifier>/',
        'curriculum/groups/<str:identifier>/modules/', 'curriculum/modules/',
        'curriculum/modules/<str:identifier>/', 'curriculum/preview/module-session-plan/',
        'curriculum/teams-meetings/', 'curriculum/teams-meetings/<str:live_session_id>/schedule/',
        'curriculum/teams-meetings/<str:live_session_id>/artifacts/',
    }
    source = Path(__file__).resolve().parents[2] / 'urls.py'
    selected = [node for node in ast.walk(ast.parse(source.read_text())) if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name) and node.func.id == 'path' and node.args
                and isinstance(node.args[0], ast.Constant) and node.args[0].value in routes]
    assert {node.args[0].value for node in selected} == routes
    env = dict(path=path, views=views, tracked_save=tracked_save, teams_staff_required=teams_staff_required,
               teams_meeting_collection=teams_meeting_collection)
    return [eval(compile(ast.Expression(node), str(source), 'eval'), env) for node in selected]


urlpatterns = [path('curriculum_api/', include(study_routes()))]


def query(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall() if cursor.description else []


def capture_definition(function, **extra):
    statements = []
    class Recorder:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def execute(self, sql, params=()):
            assert not params
            statements.append(sql)
    fake = SimpleNamespace(vendor='postgresql', cursor=Recorder)
    values = dict(connection=fake, _TABLE_COLUMNS_CACHE={},
                  authoring_json_type=lambda: 'jsonb',
                  authoring_table_name=views.authoring_table_name,
                  quote_ident=lambda name: f'"{name}"', column_names=lambda _: set(),
                  ensure_live_sessions_table=lambda: None,
                  provision_course_pricing=lambda _: None, **extra)
    function(**{name: values[name] if name in values else getattr(views, name)
                for name in inspect.signature(function).parameters})
    return statements


def add_columns(create, fields):
    before, after = create.rsplit(')', 1)
    return before.rstrip() + ',\n' + fields + ')' + after


POLICY_FIELDS = """
    calendar_country_code varchar(2) REFERENCES curriculum.calendar_countries(country_code),
    observe_public_holidays boolean,
    weekend_days_mode varchar(10) NOT NULL DEFAULT 'inherit' CHECK(weekend_days_mode IN ('inherit','override')),
    weekend_days text[] NOT NULL DEFAULT ARRAY[]::text[] CHECK(cardinality(weekend_days)<=7 AND
        weekend_days <@ ARRAY['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday']::text[])
"""


def schema_statements():
    from curriculum_api.catalogue.infrastructure.authoring_schema import provision_module_authoring_tables
    from curriculum_api.meetings.infrastructure.tracking_schema import (
        provision_live_sessions_table, provision_live_session_tracking_tables)
    statements = [
        'CREATE SCHEMA curriculum', 'CREATE SCHEMA "Learner"', 'CREATE SCHEMA login', 'CREATE SCHEMA enrolment',
        '''CREATE TABLE curriculum.calendar_countries(country_code varchar(2) PRIMARY KEY,
           country_name text NOT NULL,is_supported boolean NOT NULL,default_weekend_days text[] NOT NULL)''',
        '''CREATE TABLE curriculum.programmes(programme_id varchar(255) PRIMARY KEY,name text NOT NULL,
           sub text,standard text,level text,owner text,created_by text,color text,description text,
           structure_type text,status text NOT NULL DEFAULT 'active',standard_ref text,standard_version text,
           created_at timestamp DEFAULT now(),updated_at timestamp DEFAULT now())''',
    ]
    removed = {'calendar_policy','session_holidays','holiday_ids','excluded_holiday_ids',
               'selected_holidays','holidays_in_range','holiday_summary','training_plan_ids','group_ids','module_names',
               # Replaced below with the constrained canonical fixture columns.
               'calendar_country_code', 'observe_public_holidays', 'weekend_days_mode', 'weekend_days'}
    captured = capture_definition(provision_module_authoring_tables)
    captured += capture_definition(provision_live_sessions_table)
    captured += capture_definition(provision_live_session_tracking_tables)
    for statement in captured:
        # Only reviewed CREATE statements reach PostgreSQL. The normalized
        # holiday link definition below supersedes the old lightweight fixture.
        sql = re.sub(r'--[^\n]*', '', statement).strip()
        if not re.match(r'create (?:unique )?(?:table|index)\b', sql, re.I):
            continue
        if 'cohort_calendar_holidays' in sql:
            continue
        if re.match(r'create table', sql, re.I):
            table = re.match(r'create table if not exists "curriculum"\."([^"]+)"', sql, re.I).group(1)
            sql = '\n'.join(line for line in sql.splitlines()
                            if not any(re.match(r'\s*' + name + r'\s', line) for name in removed))
            if table == 'modules':
                sql = add_columns(sql, 'weeks_number integer, ' + POLICY_FIELDS)
            if table == 'cohorts':
                sql = add_columns(sql, POLICY_FIELDS)
            if table == 'live_sessions':
                sql = add_columns(sql, "online_meeting_id text NOT NULL DEFAULT '', join_meeting_code text NOT NULL DEFAULT '', join_passcode text NOT NULL DEFAULT '', dial_in_join_url text NOT NULL DEFAULT ''")
        statements.append(sql)
    canonical = []
    with patch.object(country_calendar_sync_fixture, 'query', side_effect=lambda sql, params=(): canonical.append(sql)):
        country_calendar_sync_fixture.create_schema()
    # Exact previously verified definitions, including ownership FKs, identity,
    # source uniqueness, allowed sync statuses and include/exclude constraints.
    statements += [sql for sql in canonical if any(sql.startswith('CREATE TABLE curriculum.' + name + '(')
                   for name in ('country_holiday_calendars','calendar_holidays','cohort_calendar_holidays','module_calendar_holidays'))]
    statements += [
        # Exact CREATE contract from backend/sql/teams_calendar_create_claims.sql.
        # The real idempotency/lease guard remains active in mocked Graph tests.
        '''CREATE TABLE curriculum.teams_calendar_create_claims (
           module_key varchar(300) PRIMARY KEY,token varchar(64) NOT NULL,
           status varchar(16) NOT NULL CHECK(status IN ('creating','done','uncertain')),
           outcome_status integer,outcome_code varchar(80) NOT NULL DEFAULT '',
           live_session_id varchar(128) NOT NULL DEFAULT '',
           claimed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
           lease_until timestamptz NOT NULL,finished_at timestamptz)''',
        'CREATE TABLE curriculum.cache_epoch(id integer PRIMARY KEY,epoch bigint NOT NULL DEFAULT 0)',
        'CREATE TABLE curriculum.week_templates(id varchar(128) PRIMARY KEY,title text,status text)',
        'CREATE TABLE curriculum.week_template_components(id varchar(128) PRIMARY KEY,week_template_id varchar(128),type text,title text)',
        # Empty current-schema dependencies of the unchanged KSB propagation
        # reader. No learner identity or progress record is seeded by this suite.
        'CREATE TABLE "Learner".learners(id bigint PRIMARY KEY,aptem_id bigint)',
        '''CREATE TABLE "Learner".learner_progress_entries(id bigint PRIMARY KEY,
           learner_id bigint REFERENCES "Learner".learners(id),reporting_month varchar(7),
           curriculum_component_ref text,component_ref text,deleted_at timestamptz)''',
        '''CREATE TABLE "Learner".learner_journal_rows(id bigint PRIMARY KEY,
           learner_id bigint REFERENCES "Learner".learners(id),
           progress_id bigint REFERENCES "Learner".learner_progress_entries(id),
           month varchar(7),activity_id text,deleted_at timestamptz)''',
        '''CREATE TABLE "Learner".ksb_learner_activity_mappings(
           learner_id bigint REFERENCES "Learner".learners(id),source_kind text,
           activity_id text,source_preference text)''',
    ]
    return statements


def model_statements():
    """Use current auth/staff ORM definitions, moving deferred FKs into CREATE."""
    from learner_api.models import StaffUser
    from login.models import LoginAccount, LoginSession, LoginAudit
    sqls = []
    with connection.schema_editor(collect_sql=True, atomic=False) as editor:
        for model in (StaffUser, LoginAccount, LoginSession, LoginAudit):
            editor.create_model(model)
    creates, trailing = {}, []
    for sql in editor.collected_sql:
        match = re.match(r'CREATE TABLE (.+?) \(', sql)
        if match:
            creates[match[1]] = sql
        elif re.match(r'ALTER TABLE .+ ADD CONSTRAINT ', sql):
            match = re.match(r'ALTER TABLE (.+?) ADD (CONSTRAINT .+);$', sql)
            assert match and match[1] in creates, sql
            creates[match[1]] = add_columns(creates[match[1]], match[2])
        else:
            assert re.match(r'CREATE (UNIQUE )?INDEX ', sql), sql
            trailing.append(sql)
    return list(creates.values()) + trailing


class StudyWeeksFixture(CurriculumPersistenceFixtures, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        connection.ensure_connection()
        assert getattr(sys, '_study_isolation_verified', False), 'Isolated StudyWeeks runtime required'
        cls.configuration = override_settings(ROOT_URLCONF=__name__, MIDDLEWARE=['login.middleware.LoginSessionMiddleware'])
        cls.configuration.enable()
        cls.addClassCleanup(cls.configuration.disable)
        assert not query("SELECT table_name FROM information_schema.tables WHERE table_schema IN ('curriculum','login','Learner','enrolment')"), 'Refuse existing fixture tables'
        statements = schema_statements() + model_statements()
        sys._study_allowed_ddl = set(statements)
        try:
            for sql in statements:
                query(sql)
        finally:
            sys._study_allowed_ddl = set()
        print('STUDY_SCHEMA_INITIALIZATION ' + json.dumps(statements), flush=True)
        cls.fixture_tables = [row[0] for row in query("SELECT quote_ident(table_schema)||'.'||quote_ident(table_name) FROM information_schema.tables WHERE table_schema IN ('curriculum','login','Learner','enrolment') ORDER BY table_name")]

    def setUp(self):
        self.client = Client()
        cache.clear()
        views.reset_schema_ready_flags()
        views.invalidate_curriculum_cache()
        query("INSERT INTO curriculum.calendar_countries VALUES ('GB','England',true,'{Saturday,Sunday}'),('SA','Saudi Arabia',true,'{Friday,Saturday}'),('US','United States',true,'{Saturday,Sunday}')")
        query('INSERT INTO curriculum.cache_epoch VALUES(1,0)')
        self.addCleanup(self.clear_synthetic_rows)

    def clear_synthetic_rows(self):
        # FK-respecting cleanup of only this class's newly created tables.
        remaining = list(self.fixture_tables)
        while remaining:
            removed = []
            for table in remaining:
                try:
                    query('DELETE FROM ' + table)
                except Exception as error:
                    if getattr(error.__cause__, 'sqlstate', None) not in {'23503', '23001'}:
                        raise
                else:
                    removed.append(table)
            assert removed, 'Unresolvable fixture foreign keys'
            remaining = [name for name in remaining if name not in removed]
        cache.clear()
        connections.close_all()

    def canonical_holidays(self, holidays):
        """Persist a synthetic local calendar definition, never private JSON."""
        for number, holiday in enumerate(holidays):
            identity = 'STUDY-' + holiday['startDate'] + '-' + str(number)
            query("INSERT INTO curriculum.calendar_holidays(id,source_kind,source_record_id,label,start_date,end_date,country_code) VALUES (%s,'local',%s,%s,%s,%s,'GB') ON CONFLICT(id) DO NOTHING",
                  [identity, identity, holiday['label'], holiday['startDate'], holiday.get('endDate', holiday['startDate'])])
