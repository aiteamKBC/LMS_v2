"""Batch 2 only: synthetic schema, actual holiday owners, isolated PostgreSQL."""
import inspect
import threading
import unittest
from unittest.mock import Mock, patch

from django.conf import settings
from django.db import connection, transaction, IntegrityError
from django.http import JsonResponse
from curriculum_api import calendar_holidays as calendar
from curriculum_api.catalogue.api import cohort_commands
from curriculum_api.catalogue.application.cohort_calendar import serialize_holiday_row
from curriculum_api.catalogue.domain.holiday_selection import AmbiguousHolidayIdentity, england_calendar_rows
from curriculum_api.catalogue.tests.test_holiday_boundary_no_db import request, response, views
from phase1f_tests.image import holiday_boundary_postgresql as base

SCHEMA = 'phase2_holiday_sources'


class HolidaySourcesPostgreSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema_patch = patch.object(base, 'SCHEMA', SCHEMA)
        cls.schema_patch.start()
        cls.addClassCleanup(cls.schema_patch.stop)
        base.HolidayBoundaryPostgreSQL.setUpClass()
        # Metadata-verified ownership and relationship constraints, synthetic
        # parents only. These statements never run against an existing database.
        base.query(f'''CREATE TABLE {SCHEMA}.calendar_countries (country_code varchar(2) PRIMARY KEY)''')
        base.query(f'''CREATE TABLE {SCHEMA}.country_holiday_calendars (
            id varchar(16) PRIMARY KEY, country varchar(2) NOT NULL REFERENCES {SCHEMA}.calendar_countries(country_code)
            ON UPDATE RESTRICT ON DELETE RESTRICT, UNIQUE(id,country))''')
        base.query(f'''ALTER TABLE {SCHEMA}.calendar_holidays
            ADD CHECK(start_date <= end_date),
            ADD CHECK(source_kind IN ('local','england_official','country_official')),
            ADD CHECK((source_kind='country_official' AND country_code IS NOT NULL AND country_calendar_id IS NOT NULL)
                OR (source_kind='england_official' AND country_code='GB' AND country_calendar_id IS NULL)
                OR (source_kind='local' AND country_calendar_id IS NULL)),
            ADD FOREIGN KEY(country_code) REFERENCES {SCHEMA}.calendar_countries(country_code) ON UPDATE RESTRICT ON DELETE RESTRICT,
            ADD FOREIGN KEY(country_calendar_id,country_code) REFERENCES {SCHEMA}.country_holiday_calendars(id,country)
                ON UPDATE RESTRICT ON DELETE RESTRICT''')
        base.query(f"INSERT INTO {SCHEMA}.calendar_countries VALUES ('GB'),('SA')")
        base.query(f"INSERT INTO {SCHEMA}.country_holiday_calendars VALUES ('SA:2026','SA')")

    def setUp(self):
        base.HolidayBoundaryPostgreSQL.clear(self)
        base.query(f"INSERT INTO {SCHEMA}.modules VALUES ('MODULE')")
        self.scope = base.scope(False)
        self.scope.__enter__()
        self.addCleanup(self.scope.__exit__, None, None, None)

    def seed(self, canonical, public, kind='local', country=None, calendar_id=None, archived=False):
        base.query(f'''INSERT INTO {SCHEMA}.calendar_holidays
            (id,source_kind,source_record_id,label,start_date,end_date,category,country_code,country_calendar_id,is_archived)
            VALUES (%s,%s,%s,'Synthetic holiday','2026-12-25','2026-12-25','Public holiday',%s,%s,%s)''',
            [canonical,kind,public,country,calendar_id,archived])

    def link(self, canonical, owner='cohort', decision='include'):
        table, key, value = ('cohort_calendar_holidays','cohort_id','TARGET') if owner == 'cohort' else (
            'module_calendar_holidays','module_catalogue_id','MODULE')
        base.query(f'INSERT INTO {SCHEMA}.{table} ({key},calendar_holiday_id,decision) VALUES (%s,%s,%s)',
                   [value,canonical,decision])

    def links(self):
        return [base.query(f'SELECT * FROM {SCHEMA}.{table} ORDER BY id')
                for table in ('cohort_calendar_holidays','module_calendar_holidays')]

    def withdraw(self):
        calendar.apply_official({}, [], [], [{'date':'2026-12-25'}], 'synthetic')

    def test_sources_country_metadata_and_public_shapes(self):
        self.seed('local:x','local')
        self.seed('england:x','england','england_official','GB')
        self.seed('country:x','country','country_official','SA','SA:2026')
        rows = calendar.rows()
        self.assertEqual({serialize_holiday_row(r)['source'] for r in rows}, {'authored','gov.uk','calendarific'})
        country = calendar.holiday_row('country')
        self.assertEqual((country['country_code'],country['country_calendar_id']), ('SA','SA:2026'))
        self.assertEqual(serialize_holiday_row(country)['country'], 'SA')
        self.assertEqual({r['id'] for r in england_calendar_rows(rows)}, {'local','england'})
        self.assertEqual([r['id'] for r in calendar.rows(calendar.OFFICIAL)], ['england'])

    def test_archived_official_sources_stay_hidden_and_authored_visibility_remains(self):
        self.seed('local:x','local',archived=True)
        self.seed('england:x','england','england_official','GB',archived=True)
        self.seed('country:x','country','country_official','SA','SA:2026',archived=True)
        self.assertEqual([r['id'] for r in calendar.rows()], ['local'])
        self.assertEqual(views.get_holiday_rows(), [])
        self.assertEqual([r['id'] for r in views.get_holiday_rows(include_archived=True)], ['local'])

    def test_both_official_sources_reject_edits_and_preserve_rows(self):
        self.seed('england:x','england','england_official','GB')
        self.seed('country:x','country','country_official','SA','SA:2026')
        before = base.query(f'SELECT * FROM {SCHEMA}.calendar_holidays ORDER BY id')
        for identifier in ('england','country','england:x','country:x'):
            for method in ('PATCH','DELETE'):
                self.assertEqual(views.curriculum_holiday_detail(request(method, {'label':'Forbidden'}), identifier).status_code, 405)
        self.assertEqual(base.query(f'SELECT * FROM {SCHEMA}.calendar_holidays ORDER BY id'), before)

    def test_shared_public_identity_rejected_by_all_detail_methods(self):
        self.seed('local:x','shared')
        self.seed('country:x','shared','country_official','SA','SA:2026')
        before = base.query(f'SELECT * FROM {SCHEMA}.calendar_holidays ORDER BY id')
        for method in ('GET','PATCH','DELETE'):
            self.assertEqual(views.curriculum_holiday_detail(request(method, {'label':'Forbidden'}), 'shared').status_code, 409)
        self.assertEqual(base.query(f'SELECT * FROM {SCHEMA}.calendar_holidays ORDER BY id'), before)
        self.assertEqual(views.curriculum_holiday_detail(request('GET'), 'local:x').status_code, 200)

    def test_canonical_and_unique_public_ids_resolve_without_rewriting_stored_ids(self):
        self.seed('kept-primary-key','legacy-public')
        for identifier in ('legacy-public','kept-primary-key'):
            row = calendar.holiday_row(identifier)
            self.assertEqual((row['id'],row['calendar_holiday_id']), ('legacy-public','kept-primary-key'))
        result = views.curriculum_holiday_detail(request('PATCH', {'label':'Updated'}), 'kept-primary-key')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(base.query(f'SELECT id,source_record_id,label FROM {SCHEMA}.calendar_holidays'),
                         [{'id':'kept-primary-key','source_record_id':'legacy-public','label':'Updated'}])

    def test_ambiguous_stored_exclusions_refuse_read_without_changing_relationships(self):
        from curriculum_api.catalogue.application.cohort_calendar import cohort_holiday_details
        from curriculum_api.catalogue.application.inherited_calendar import scheduling_holidays_from
        from curriculum_api.calendar_policy import apply_holiday_choices
        self.seed('local:x', 'shared')
        self.seed('country:x', 'shared', 'country_official', 'SA', 'SA:2026')
        self.link('country:x', decision='exclude')
        before = self.links()
        excluded = calendar.cohort_choices(['TARGET'])['TARGET']['excluded']
        rows = calendar.rows()
        calls = (
            lambda: cohort_holiday_details(rows, excluded, '2026-01-01', '2026-12-31'),
            lambda: scheduling_holidays_from(rows, '2026-01-01', excluded),
            lambda: apply_holiday_choices({'excludedHolidayIds': excluded, 'manualHolidays': [],
                                           'observePublicHolidays': True}, rows),
        )
        for call in calls:
            with self.assertRaises(AmbiguousHolidayIdentity):
                call()
        self.assertEqual(self.links(), before)

    def test_hidden_official_row_does_not_make_shared_identity_unique(self):
        self.seed('local:x','shared')
        self.seed('country:x','shared','country_official','SA','SA:2026',archived=True)
        self.assertEqual(views.curriculum_holiday_detail(request('GET'),'shared').status_code,409)
        self.assertEqual(views.curriculum_holiday_detail(request('GET'),'country:x').status_code,404)

    def test_hidden_archived_or_country_filtered_collision_cannot_exclude_visible_holiday(self):
        from curriculum_api.catalogue.application.cohort_calendar import cohort_holiday_details
        from curriculum_api.catalogue.application.inherited_calendar import scheduling_holidays_from
        from curriculum_api.calendar_policy import apply_holiday_choices
        self.seed('local:x', 'shared')
        self.seed('country:x', 'shared', 'country_official', 'SA', 'SA:2026', archived=True)
        self.link('country:x', decision='exclude')
        before = self.links()
        rows = views.get_holiday_rows()
        self.assertEqual([r['calendar_holiday_id'] for r in rows], ['local:x'])
        self.assertNotIn('_ambiguous_public_id', serialize_holiday_row(rows[0]))
        excluded = calendar.cohort_choices(['TARGET'])['TARGET']['excluded']
        for read in (
            lambda: cohort_holiday_details(rows, excluded, '2026-01-01', '2026-12-31'),
            lambda: scheduling_holidays_from(rows, '2026-01-01', excluded),
            lambda: apply_holiday_choices({'excludedHolidayIds': excluded, 'manualHolidays': [],
                                           'observePublicHolidays': True}, england_calendar_rows(rows)),
        ):
            with self.assertRaises(AmbiguousHolidayIdentity):
                read()
        self.assertEqual(self.links(), before)

    def test_choice_ambiguity_rolls_back_without_losing_existing_selections(self):
        self.seed('local:x','shared')
        self.seed('country:x','shared','country_official','SA','SA:2026')
        self.link('country:x')
        before = self.links()
        with self.assertRaises(AmbiguousHolidayIdentity):
            calendar.store_cohort_choices({'cohort_id':'TARGET','holiday_ids':['shared']}, [])
        self.assertEqual(self.links(), before)

    def test_omitted_choices_keep_canonical_ids_even_when_public_ids_collide(self):
        self.seed('local:x','shared')
        self.seed('country:x','shared','country_official','SA','SA:2026')
        self.link('country:x')
        row = {'cohort_id':'TARGET'}
        calendar.store_cohort_choices({'excluded_holiday_ids':[]}, [row])
        self.assertEqual([(r['calendar_holiday_id'],r['decision']) for r in self.links()[0]], [('country:x','include')])
        self.assertEqual(row['holiday_ids'], ['shared'])

    def test_canonical_choice_duplicates_and_exclusion_precedence(self):
        self.seed('local:x','shared')
        self.seed('country:x','shared','country_official','SA','SA:2026')
        calendar.store_cohort_choices({'cohort_id':'TARGET','holiday_ids':['country:x','country:x'],
                                      'excluded_holiday_ids':['country:x']}, [])
        self.assertEqual([(r['calendar_holiday_id'],r['decision']) for r in self.links()[0]], [('country:x','exclude')])

    def test_withdrawal_protects_cohort_module_both_and_deletes_only_unreferenced(self):
        for owners in (('cohort',),('module',),('cohort','module'),()):
            with self.subTest(owners=owners):
                base.HolidayBoundaryPostgreSQL.clear(self)
                base.query(f"INSERT INTO {SCHEMA}.modules VALUES ('MODULE')")
                self.seed('stable','withdrawn','england_official','GB')
                for owner in owners:
                    self.link('stable',owner)
                before = self.links()
                self.withdraw()
                self.assertEqual(self.links(), before)
                self.assertEqual(base.query(f'SELECT id,is_archived FROM {SCHEMA}.calendar_holidays'),
                                 [{'id':'stable','is_archived':True}] if owners else [])

    def test_reactivation_keeps_canonical_identity_and_all_relationships(self):
        self.seed('non-generated-existing-pk','returned','england_official','GB')
        self.link('non-generated-existing-pk')
        self.link('non-generated-existing-pk','module','exclude')
        self.withdraw()
        before = self.links()
        item = dict(id='returned',title='Returned',date='2026-12-25',notes='',bunting=False)
        calendar.apply_official({item['date']:item}, [item], [], [], 'synthetic')
        self.assertEqual(self.links(), before)
        self.assertEqual(base.query(f'SELECT id,is_archived,country_code FROM {SCHEMA}.calendar_holidays'),
                         [{'id':'non-generated-existing-pk','is_archived':False,'country_code':'GB'}])

    def test_withdrawal_atomic_rollback_and_foreign_key_restrictions(self):
        self.seed('stable','withdrawn','england_official','GB')
        self.link('stable','module')
        before = self.links()
        with transaction.atomic():
            self.withdraw()
            transaction.set_rollback(True)
        self.assertEqual(base.query(f'SELECT is_archived FROM {SCHEMA}.calendar_holidays'), [{'is_archived':False}])
        self.assertEqual(self.links(), before)
        with self.assertRaises(IntegrityError), transaction.atomic():
            base.query(f"DELETE FROM {SCHEMA}.calendar_holidays WHERE id='stable'")

    def test_official_insert_sets_gb_ownership_and_invalid_ownership_is_rejected(self):
        item = dict(id='new',title='New',date='2026-12-25',notes='',bunting=False)
        calendar.apply_official({item['date']:item}, [item], [], [], 'synthetic')
        self.assertEqual(base.query(f'SELECT country_code,country_calendar_id FROM {SCHEMA}.calendar_holidays'),
                         [{'country_code':'GB','country_calendar_id':None}])
        for kind,country,calendar_id in [('country_official','SA',None),('england_official','SA',None),
                                          ('local','SA','SA:2026'),('country_official','GB','SA:2026')]:
            with self.subTest(kind=kind,country=country), self.assertRaises(IntegrityError), transaction.atomic():
                self.seed('invalid','invalid',kind,country,calendar_id)

    def test_cohort_create_409_rolls_back_a_real_partial_insert(self):
        self.seed('local:x','shared')
        self.seed('country:x','shared','country_official','SA','SA:2026')
        def persist(*args,**kwargs):
            base.query(f"INSERT INTO {SCHEMA}.cohorts VALUES ('NEW')")
            calendar.store_cohort_choices({'cohort_id':'NEW','holiday_ids':['shared']}, [])
        caps = {k:Mock() for k in inspect.signature(cohort_commands.create_curriculum_cohort).parameters if k != 'payload'}
        caps.update(connection_alias='default', transaction=transaction, require_fields=lambda p,f: [], clean_str=lambda v:str(v or ''),
                    canonical_programme_id=lambda *a:'P', unique_cohort_id=lambda *a:'NEW',
                    format_date=lambda v:str(v or ''), parse_notes_id_list=lambda v:list(v or []),
                    archived_authoring_ids=lambda *a:set(), cohort_authoring_detail_rows=lambda:[],
                    persist_cohort_authoring_detail=persist, JsonResponse=JsonResponse,
                    json_error=lambda message,**kw:JsonResponse({'error':message},**kw))
        result = cohort_commands.create_curriculum_cohort({'name':'New','programme':'P','endDate':'2026-12-31'},**caps)
        self.assertEqual(result.status_code,409)
        self.assertEqual(base.query(f"SELECT * FROM {SCHEMA}.cohorts WHERE cohort_id='NEW'"),[])

    def test_cohort_patch_409_rolls_back_prior_fields_and_choices(self):
        self.seed('local:x','shared')
        self.seed('country:x','shared','country_official','SA','SA:2026')
        self.link('country:x')
        before = self.links()
        def update(identifier, values, **kw):
            base.query(f"INSERT INTO {SCHEMA}.cohorts VALUES ('PARTIAL')")
            calendar.store_cohort_choices({'cohort_id':identifier, **values}, [])
        class RenameConflict(ValueError): pass
        caps = {k:Mock() for k in inspect.signature(cohort_commands.curriculum_cohort_detail).parameters
                if k not in ('request','identifier')}
        caps.update(connection_alias='default', transaction=transaction, resolve_cohort_row=lambda x:{'cohort_id':'TARGET'},
                    fetch_cohort_row=lambda x:{'cohort_id':'TARGET'},
                    clean_str=lambda v:str(v or ''), format_date=lambda v:'', parse_json_value=lambda v,d:d,
                    json_body=lambda r:{'holidayIds':['shared']}, parse_notes_id_list=lambda v:list(v or []),
                    json_db_value=lambda v:v, requested_expected_revision=lambda *a:'',
                    curriculum_name_only_patch=lambda p:False, apprenticeship_end_override_sent=lambda p:False,
                    cohort_rename_bindings=lambda:(RenameConflict,Mock()), update_cohort_fields=update,
                    json_error=lambda message,**kw:JsonResponse({'error':message},**kw))
        result = cohort_commands.curriculum_cohort_detail(request('PATCH'),'TARGET',**caps)
        self.assertEqual(result.status_code,409)
        self.assertEqual(base.query(f"SELECT * FROM {SCHEMA}.cohorts WHERE cohort_id='PARTIAL'"),[])
        self.assertEqual(self.links(),before)

    def test_concurrent_committed_module_link_is_observed_before_withdrawal(self):
        import psycopg
        self.seed('stable','withdrawn','england_official','GB')
        inserted, release = threading.Event(), threading.Event()
        errors = []
        db = settings.DATABASES['default']
        def writer():
            try:
                with psycopg.connect(host=db['HOST'],port=db['PORT'],dbname=db['NAME'],user=db['USER'],
                                     password=db['PASSWORD'],connect_timeout=5,
                                     options='-c statement_timeout=5000') as conn:
                    conn.execute(f"INSERT INTO {SCHEMA}.module_calendar_holidays (module_catalogue_id,calendar_holiday_id) VALUES ('MODULE','stable')")
                    inserted.set()
                    if not release.wait(3):
                        raise AssertionError('No parent lock reached')
            except Exception as exc:
                errors.append(type(exc).__name__)
                inserted.set()
        worker = threading.Thread(target=writer,name='batch2-synthetic-fk')
        worker.start()
        try:
            self.assertTrue(inserted.wait(3))
            self.assertEqual(errors,[])
            def release_at_lock(execute,sql,params,many,context):
                if 'order by id for update' in sql.lower():
                    release.set()
                return execute(sql,params,many,context)
            with connection.execute_wrapper(release_at_lock):
                self.withdraw()
        finally:
            release.set()
            worker.join(4)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors,[])
        self.assertEqual(base.query(f'SELECT id,is_archived FROM {SCHEMA}.calendar_holidays'),[{'id':'stable','is_archived':True}])
        self.assertEqual([r['calendar_holiday_id'] for r in self.links()[1]],['stable'])

    def test_link_waiting_behind_withdrawal_lock_survives_archiving(self):
        import psycopg
        self.seed('stable','withdrawn','england_official','GB')
        self.link('stable')
        started = threading.Event()
        errors = []
        db = settings.DATABASES['default']
        def writer():
            try:
                with psycopg.connect(host=db['HOST'],port=db['PORT'],dbname=db['NAME'],user=db['USER'],
                                     password=db['PASSWORD'],connect_timeout=5,options='-c statement_timeout=5000') as conn:
                    started.set()
                    conn.execute(f"INSERT INTO {SCHEMA}.module_calendar_holidays (module_catalogue_id,calendar_holiday_id) VALUES ('MODULE','stable')")
            except Exception as exc:
                errors.append(type(exc).__name__)
                started.set()
        worker = threading.Thread(target=writer,name='batch2-synthetic-fk')
        try:
            with transaction.atomic():
                base.query(f"SELECT id FROM {SCHEMA}.calendar_holidays WHERE id='stable' FOR UPDATE")
                worker.start()
                self.assertTrue(started.wait(3))
                self.withdraw()
            worker.join(4)
        finally:
            if worker.ident is not None:
                worker.join(4)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors,[])
        self.assertEqual(base.query(f'SELECT is_archived FROM {SCHEMA}.calendar_holidays'),[{'is_archived':True}])
        self.assertEqual([r['calendar_holiday_id'] for r in self.links()[1]],['stable'])
