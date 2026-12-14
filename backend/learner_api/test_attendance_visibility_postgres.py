"""Full attendance history versus completion credit, on disposable PostgreSQL.

Run with scripts/test_required_attendance_postgres.py and this module label.
Real enrolment/profile/plan and KBC SQL readers execute. Teams and ancillary
activity/recovery services use synthetic fixtures; no external calls or migrations.
"""
import json
import unittest
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.db import connection
from django.test import RequestFactory

from learner_api import attendance, attendance_lectures as lectures
from learner_api import lecture_progress
from learner_api.models import EnrolmentUser, LearnerProfile


NOW = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)


class AttendanceVisibilityPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        port = getattr(settings, 'R702_ISOLATED_POSTGRES_PORT', None)
        assert port and connection.settings_dict['HOST'] == '127.0.0.1'
        assert int(connection.settings_dict['PORT']) == port
        with connection.cursor() as cur:
            cur.execute("SELECT current_setting('neon.branch_id',true)")
            assert not cur.fetchone()[0]
            cur.execute('CREATE SCHEMA "Learner"; CREATE SCHEMA "Coach"; CREATE SCHEMA curriculum; CREATE SCHEMA enrolment')
            # Only disposable fixture tables: no production migrations/signals.
            for model in (EnrolmentUser, LearnerProfile):
                table = connection.ops.quote_name(model._meta.db_table)
                columns = ','.join(f'{connection.ops.quote_name(f.column)} {f.db_type(connection)}'
                                   for f in model._meta.local_fields if f.column and f.db_type(connection))
                cur.execute(f'CREATE TABLE {table} ({columns})')
            cur.execute('''ALTER TABLE "Learner".learners ADD COLUMN coach_name text, ADD COLUMN coach_email text;
                CREATE TABLE "Learner".learner_training_plan_modules
                (id bigint, learner_id bigint, position integer, curriculum_module_id text);
                CREATE TABLE curriculum.modules (module_catalogue_id text, title text);
                CREATE TABLE "Coach".coach_absence_report (id bigint, learner_id bigint,
                    attendance_id text,status text,session_title text,created_at timestamp,
                    updated_at timestamp,recovery_method text,catchup_event_key text);
                CREATE TABLE "Coach".coach_calendar_event (id bigint,learner_id bigint,
                    learner_email text,event_type text,status text,updated_at timestamp,scheduled_date date);
                CREATE TABLE "Learner".learner_progress_entries (id bigint,learner_id bigint,
                    feed_title text,component_title text,feed_action text,feed_occurred_at timestamp,
                    kind text,feed_kind text);
                CREATE TABLE public.kbc_attendance ("ID" text,"Email" text,"key" text,
                    "date" date,"Attendance" integer,attendance_status text,module text,
                    lecture_name text,created_at timestamp)''')

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.account = SimpleNamespace(pk=1, role='learner', subject_id=101)
        self.replace('login.permissions.authenticate_request', side_effect=lambda request: self.account)
        self.replace('login.permissions._auth_gate_enabled', return_value=True)
        self.replace('django.utils.timezone.now', return_value=NOW)
        self.replace('learner_api.catchup_outcomes.sync_catchup_outcomes', return_value=([], []))
        self.replace('learner_api.learner_coach_columns.learner_coach_keyed', return_value=False)
        self.replace('learner_api.attendance_mode.read_mode_context', return_value=(
            {'mode':'live','requestedMode':None,'updatedAt':None}, {}, {}))
        self.replace('learner_api.live_attendance_reporting.delivery_timeline', return_value=('live', []))
        self.replace('learner_api.attendance._live_register_rows', return_value=[])
        self.replace('learner_api.attendance.fetch_verified_teams_attendance_rows', return_value=[])
        self.replace('learner_api.attendance_lectures.read_cancelled_native_occurrences', return_value=[])
        self.replace('learner_api.attendance_lectures.read_legacy_metadata', return_value=({}, []))
        self.replace('learner_api.attendance_lectures.read_native_components', return_value=([], []))
        self.replace('learner_api.lecture_progress.read_classifications', return_value=[])
        self.replace('learner_api.attendance_confirmation.read_confirmations', return_value=[])
        for name in ('shared_teams_attendance.apply_shared_attendance',
                     'parallel_attendance.apply_parallel_attendance',
                     'recorded_attendance.apply_recorded_attendance',
                     'attendance_lectures._apply_completed_catchups',
                     'attendance_lectures._apply_coach_source_adjustments',
                     'attendance_confirmation.apply_confirmations'):
            self.replace('learner_api.' + name, side_effect=lambda rows, *a, **kw: rows)
        self.scheduled = []
        for i in range(12):
            day = date(2026, 10, 1) + timedelta(days=i * 7)
            if i >= 10:
                day = date(2026, 12, 20) + timedelta(days=i-10)
            start = datetime.combine(day, datetime.min.time(), timezone.utc)
            self.scheduled.append({
                'learner_id':101,'learner_name':'Synthetic','learner_email':'one@example.invalid',
                'session_id':f'occ-{i}','occurrence_id':f'occ-{i}','live_session_id':'series',
                'module_catalogue_id':'current','module_title':'Current delivery','session_number':i+1,
                'session_date':day,'session_start_time':None,'session_end_time':None,
                'scheduled_start':start,'scheduled_end':start+timedelta(hours=2),
                'source':'microsoft-teams','attendance_status':'present' if i<5 else 'absent' if i<10 else 'upcoming',
                'attendance_report_id':'report','minutes_late':0,'catchup_completed':False,'updated_at':None,
            })
        self.replace('learner_api.attendance_lectures.read_native_occurrences',
                     side_effect=lambda source, **kw: [dict(r) for r in self.scheduled])
        with connection.cursor() as cur:
            for table in ('public.kbc_attendance','"Learner".learners',
                          connection.ops.quote_name(EnrolmentUser._meta.db_table),
                          '"Learner".learner_training_plan_modules','curriculum.modules'):
                cur.execute(f'DELETE FROM {table}')
            table = connection.ops.quote_name(EnrolmentUser._meta.db_table)
            fields = ['id','aptem_id','username','email','learner_type']
            columns = ','.join(connection.ops.quote_name(EnrolmentUser._meta.get_field(f).column) for f in fields)
            cur.execute(f'INSERT INTO {table} ({columns}) VALUES (%s,%s,%s,%s,%s)',
                        [101,'501','Synthetic','one@example.invalid','apprenticeship'])
            cur.execute('INSERT INTO "Learner".learners (id,enrolment_id,aptem_id) VALUES (248,101,501)')
            cur.execute('INSERT INTO "Learner".learner_training_plan_modules VALUES (1,248,1,\'current\')')
            cur.execute("INSERT INTO curriculum.modules VALUES ('current','Current delivery')")
            for i in range(16):
                cur.execute('INSERT INTO public.kbc_attendance VALUES (%s,%s,%s,%s,%s,%s,%s,%s,NULL)',
                    ['501','one@example.invalid',f'history-{i}',date(2026,6,1)+timedelta(days=i*7),
                     0 if i==9 else 1,None,'Former delivery A' if i==0 else 'Former delivery B',f'Lecture {i+1}'])
            # Exact current-delivery mirror; must not add a 29th lecture.
            cur.execute('INSERT INTO public.kbc_attendance VALUES (%s,%s,%s,%s,1,NULL,%s,%s,NULL)',
                ['501','one@example.invalid','mirror',self.scheduled[0]['session_date'],'Current delivery','Mirror'])
            cur.execute('''INSERT INTO public.kbc_attendance VALUES
                ('999','one@example.invalid','foreign','2026-06-01',1,NULL,'Former delivery B','Foreign',NULL)''')

    def replace(self, name, **kwargs):
        return self.stack.enter_context(patch(name, **kwargs))

    def response(self, kind='apprenticeship', target=101):
        path = f'/learner_api/attendance/{kind}/{target}/lectures/'
        return lectures.attendance_lectures(RequestFactory().get(path), kind=kind, learner_id=target)

    def payload(self, **kwargs):
        response = self.response(**kwargs)
        self.assertEqual(response.status_code, 200, response.content)
        return json.loads(response.content)

    def test_canonical_profile_keeps_all_historical_and_current_lectures_for_both_roles(self):
        for kind in ('apprenticeship','commercial'):
            payload = self.payload(kind=kind)
            self.assertEqual(payload['totals'], dict(total=28,attended=20,absent=6,covered=0,upcoming=2,attendanceRate=77))
            history = [r for r in payload['lectures'] if r['source']=='kbc-attendance']
            self.assertEqual(len(history),16)
            for i in range(16):
                rows = [r for r in history if r['sessionId']==f'history-{i}']
                self.assertEqual(len(rows),1)
                row = rows[0]
                self.assertEqual(row['status'],'absent' if i==9 else 'present')
                self.assertEqual(row['title'],f'Lecture {i+1}')
                self.assertEqual(row['date'],(date(2026,6,1)+timedelta(days=i*7)).isoformat())
                self.assertEqual(row['durationMinutes'],120)
                self.assertEqual(row['module'],'Former delivery A' if i==0 else 'Former delivery B')
            self.assertEqual(len({r['id'] for r in payload['lectures']}),28)
            self.assertNotIn('foreign',{r['sessionId'] for r in payload['lectures']})
            self.assertIn({'id':'native:current','title':'Current delivery'},payload['modules'])

    def test_api_parity_with_compact_lecture_progress_and_unchanged_denominators(self):
        payload = self.payload()
        source = EnrolmentUser.all_learners.get(pk=101)
        compact = lecture_progress.read_lecture_progress(source)['programme']
        self.assertEqual(compact,dict(total=28,attended=20,absent=6,upcoming=2,inProgress=0,unmarked=0,percent=71.4))
        self.assertEqual(payload['totals']['attendanceRate'],77)  # Existing elapsed-only metric.
        self.assertEqual(payload['summary']['sessions'],26)

    def test_missing_module_mapping_keeps_owned_history_without_fuzzy_assignment(self):
        with connection.cursor() as cur:
            cur.execute('DELETE FROM "Learner".learner_training_plan_modules')
        payload = self.payload()
        self.assertEqual(sum(r['source']=='kbc-attendance' for r in payload['lectures']),16)
        self.assertTrue(all(r['moduleId'].startswith('legacy:') for r in payload['lectures'] if r['source']=='kbc-attendance'))

    def test_ambiguous_same_day_mapping_does_not_erase_historical_evidence(self):
        self.scheduled.append({**self.scheduled[0],'session_id':'other','occurrence_id':'other'})
        payload = self.payload()
        self.assertEqual(sum(r['sessionId']=='mirror' for r in payload['lectures']),1)
        self.assertEqual(payload['totals']['total'],30)

    def test_explicit_reviewed_lineage_deduplicates_different_titles(self):
        self.replace('learner_api.attendance_lectures.LEGACY_REGISTER_MODULE_LINKS',
                     new={lectures._module_key('Verified former title'):'current'})
        with connection.cursor() as cur:
            cur.execute("UPDATE public.kbc_attendance SET module='Verified former title' WHERE \"key\"='mirror'")
        payload = self.payload()
        self.assertEqual(payload['totals']['total'],28)
        self.assertNotIn('mirror',{r['sessionId'] for r in payload['lectures']})

    def test_duplicate_source_rows_do_not_duplicate_lectures_or_attendance(self):
        with connection.cursor() as cur:
            cur.execute('INSERT INTO public.kbc_attendance SELECT * FROM public.kbc_attendance WHERE "key"=\'history-0\'')
        self.assertEqual(self.payload()['totals']['total'],28)

    def test_other_learner_and_anonymous_requests_are_rejected_before_history_read(self):
        with patch.object(attendance, 'fetch_kbc_attendance_rows', side_effect=AssertionError('Unauthorized read')):
            self.assertEqual(self.response(target=248).status_code,404)  # Canonical ID is not enrolment ID.
            self.account = None
            self.assertEqual(self.response().status_code,401)

    def test_missing_and_ambiguous_canonical_owners_fail_closed(self):
        with connection.cursor() as cur:
            cur.execute('DELETE FROM "Learner".learners')
        with patch.object(attendance, 'fetch_kbc_attendance_rows', side_effect=AssertionError('Unowned read')):
            self.assertEqual(self.response().status_code,502)
            with connection.cursor() as cur:
                cur.execute('INSERT INTO "Learner".learners (id,enrolment_id,aptem_id) VALUES (248,101,501),(249,101,501)')
            self.assertEqual(self.response().status_code,502)

    def test_monthly_and_completion_credit_still_have_no_kbc_dependency(self):
        with patch.object(attendance, 'fetch_kbc_attendance_rows', side_effect=AssertionError('Unnecessary KBC read')) as read:
            source = EnrolmentUser.all_learners.get(pk=101)
            monthly = lectures.read_workspace(source,'apprenticeship',monthly='2026-10')
            self.assertTrue(all(r['source']=='microsoft-teams' for r in monthly['lectures']))
            register = lectures.lecture_register(source,credit_projection=True,learner_profile_id=248)
            self.assertTrue(all(r['source']=='microsoft-teams' for r in register))
            read.assert_not_called()
