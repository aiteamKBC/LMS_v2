"""Release regressions: actual calendar SQL/HTTP orchestration, synthetic DB only.

The structure capability writes only the fixture's placement/settings columns;
production calendar resolution, validation, decisions, revisions and transactions
are exercised. No scheduling writer or provider is invoked by this fixture.
"""
import inspect
import json
from unittest.mock import Mock, patch

from django.db import connection, transaction
from django.http import JsonResponse
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext

from curriculum_api.catalogue.api.module_commands import curriculum_module_detail, calendar_decision_error
from curriculum_api.catalogue.api.calendar_editing import curriculum_preview_module_session_plan
from curriculum_api.catalogue.application.module_calendar import ModuleCalendarConflict
from curriculum_api.catalogue.domain.authoring_errors import ModuleAuthoringValidationError
from curriculum_api.catalogue.domain.calendar_policy import CalendarReferenceUnavailable, FIELDS
from curriculum_api.catalogue.domain.values import clean_str, parse_date, parse_int
from curriculum_api.catalogue.infrastructure import module_calendar as calendars
from curriculum_api.catalogue.infrastructure.delivery_calendar_runtime import policy_write
from curriculum_api.catalogue.infrastructure.country_calendar_reads import CalendarUnavailable
from curriculum_api.catalogue.tests.module_calendar_persistence_postgresql import read_rows, revision, choices
from curriculum_api.catalogue.tests.module_calendar_postgresql import ModuleCalendarPostgreSQL, query


def json_error(message, status=400, **extra):
    return JsonResponse({'error': message, **extra}, status=status)


class ReleaseModuleCalendar(ModuleCalendarPostgreSQL):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        query("ALTER TABLE curriculum.modules ADD COLUMN programme_id text, ADD COLUMN group_id text, ADD COLUMN title text")
        query("ALTER TABLE curriculum.cohorts ADD COLUMN programme_id text DEFAULT 'P'")
        query('CREATE TABLE curriculum.groups(group_id text PRIMARY KEY,cohort_id text REFERENCES curriculum.cohorts,programme_id text)')
        query("INSERT INTO curriculum.cohorts VALUES ('C-US','2030-01-01','2031-12-31','US',true,'inherit','{}','P')")
        query("INSERT INTO curriculum.groups VALUES ('G','C','P'),('G2','C','P'),('G-US','C-US','P')")
        query("INSERT INTO curriculum.calendar_holidays(id,source_record_id,source_kind,country_code,is_archived,label,start_date,end_date) VALUES ('U31','public-U31','country_official','US',false,'Synthetic future','2031-02-01','2031-02-01')")

    def setUp(self):
        super().setUp()
        query("UPDATE curriculum.modules SET programme_id='P',group_id='G',cohort_id='C',title='Original',start_date='2030-01-01',end_date='2030-06-01',calendar_country_code=NULL,observe_public_holidays=NULL,weekend_days_mode='inherit',weekend_days='{}'")
        self.snapshot('US', 2030)
        self.snapshot('US', 2031, identity='public-U31')
        self.invalidator = Mock()

    def data(self, identity='U', **extra):
        return {'expectedRevision': revision(), 'holidayDecisionScope': [identity],
                'holidayDecisions': [{'calendarHolidayId': identity, 'decision': 'exclude'}], **extra}

    def preview(self, data):
        request = RequestFactory().post('/preview/', data=json.dumps({'moduleCatalogueId': 'M1', 'calendarOnly': True, **data}), content_type='application/json')
        caps = {key: Mock(side_effect=AssertionError('Unexpected scheduling capability'))
                for key, value in inspect.signature(curriculum_preview_module_session_plan).parameters.items()
                if value.kind == value.KEYWORD_ONLY}
        caps.update(JsonResponse=JsonResponse, json_body=lambda request: json.loads(request.body), json_error=json_error)
        return curriculum_preview_module_session_plan(request, **caps)

    def save(self, data, *, fail=False):
        row = read_rows('modules', params=['M1'])[0]
        policy = None
        if row['calendar_country_code'] is not None or row['observe_public_holidays'] is not None or row['weekend_days_mode'] == 'override':
            policy = {'country': row['calendar_country_code'], 'observePublicHolidays': row['observe_public_holidays'],
                      'weekendDays': row['weekend_days'] if row['weekend_days_mode'] == 'override' else None}
        current = {'catalogueId': 'M1', 'title': row['title'], 'programmeId': row['programme_id'],
                   'cohortId': row['cohort_id'], 'groupId': row['group_id'], 'weekStructure': [],
                   'startDate': row['start_date'].isoformat(), 'endDate': row['end_date'].isoformat(),
                   'calendarPolicy': policy}

        def write_structure(identity, value, **kwargs):
            self.assertEqual(kwargs, {'defer_invalidation': True})
            proposed = calendars.proposed_module_context(read_rows('modules', params=[identity])[0], value)
            update = policy_write(value, proposed, 'modules')
            columns = {**{key: proposed[key] for key in ('programme_id', 'cohort_id', 'group_id', 'start_date', 'end_date')},
                       **update, 'title': value['title']}
            query('UPDATE curriculum.modules SET ' + ','.join(key + '=%s' for key in columns) + ' WHERE module_catalogue_id=%s', [*columns.values(), identity])
            transaction.on_commit(self.invalidator)
            if fail:
                raise ModuleAuthoringValidationError([{'path': 'title', 'message': 'Synthetic structure failure'}])
            return value

        caps = {key: Mock() for key, value in inspect.signature(curriculum_module_detail).parameters.items()
                if value.kind == value.KEYWORD_ONLY and value.default == value.empty}
        caps.update(JsonResponse=JsonResponse, ModuleAuthoringValidationError=ModuleAuthoringValidationError,
            AUTHORING_MODULES_TABLE='modules', COURSE_PRICING_FIELDS=[], transaction=transaction,
            clean_str=clean_str, parse_date=parse_date, parse_int=parse_int,
            json_body=lambda request: json.loads(request.body), json_error=json_error,
            requested_expected_revision=lambda request, payload: payload.get('expectedRevision', ''),
            resolve_stored_module_catalogue_id=lambda identity: identity, authoring_module_exists=lambda _: row,
            archived_programme_module_edit_error=lambda *args, **kwargs: None,
            check_structure_save=Mock(return_value=None), module_structure_revision=revision,
            prepare_module_calendar=lambda identity, payload, expected: calendars.prepare_module_decision_change(identity, payload, expected, read_revision=revision, policy_write=policy_write),
            persist_module_calendar=lambda identity, changes: calendars.persist_module_decision_change(identity, changes, invalidate=self.invalidator),
            read_module_calendar=calendars.module_decision_result,
            curriculum_name_only_patch=lambda *args, **kwargs: False,
            get_authoring_structure_payload=lambda _: current,
            resize_authoring_week_structure_preserving_content=lambda rows, count: rows,
            default_completion_payload=lambda: {}, merged_weekly_schedule=lambda *args: [], merged_week_starts_on=lambda *args: None,
            module_schedule_view=lambda value: value, tutor_assignment_delivery_day_error=lambda *args, **kwargs: None,
            module_schedule_assignment_changed=lambda *args: False, normalise_ksb_profile_source_value=lambda value: value,
            module_parent_cohort=lambda *args: None,
            save_module_authoring_structure=Mock(side_effect=write_structure),
            lock_module_structure_row=lambda identity: calendars.lock_module_owner(identity),
            stale_teams_calendar_modules=Mock(return_value=[]),
            record_conflict_response=lambda *args, **kwargs: json_error('Stale module', status=409))
        request = RequestFactory().patch('/curriculum_api/curriculum/modules/M1/', data=json.dumps(data), content_type='application/json')
        return curriculum_module_detail(request, 'M1', **caps), caps

    def assert_no_partial_save(self, before, response, caps, status=400):
        self.assertEqual(response.status_code, status, response.content)
        self.assertEqual(query('SELECT * FROM curriculum.modules ORDER BY module_catalogue_id'), before)
        self.assertEqual(choices(), [])
        self.invalidator.assert_not_called()
        caps['notify_staff_assignment_change'].assert_not_called()
        caps['stale_teams_calendar_modules'].assert_not_called()

    def test_cohort_and_group_move_matches_preview_and_preserves_hidden_links(self):
        query("INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES ('M1','A','include'),('M1','H','include'),('M2','U','include')")
        data = self.data(cohortId='C-US', groupId='G-US')
        preview = self.preview(data)
        self.assertEqual(preview.status_code, 200, preview.content)
        with transaction.atomic():
            response, caps = self.save(data)
            self.assertEqual(response.status_code, 200, response.content)
            self.invalidator.assert_not_called()
        self.assertTrue(self.invalidator.called)
        self.assertEqual(json.loads(response.content)['module']['holidayCalendar'], json.loads(preview.content)['holidayCalendar'])
        self.assertEqual(query("SELECT cohort_id,group_id,calendar_country_code FROM curriculum.modules WHERE module_catalogue_id='M1'"), [('C-US', 'G-US', None)])
        self.assertEqual(choices(), [('M1','A','include'), ('M1','H','include'), ('M1','U','exclude'), ('M2','U','include')])
        caps['notify_staff_assignment_change'].assert_not_called()
        caps['stale_teams_calendar_modules'].assert_not_called()

    def test_period_extension_makes_new_year_holiday_saveable(self):
        query("UPDATE curriculum.modules SET cohort_id='C-US',group_id='G-US' WHERE module_catalogue_id='M1'")
        data = self.data('U31', end_date='2031-06-01')
        preview = self.preview(data)
        self.assertEqual(preview.status_code, 200, preview.content)
        response, caps = self.save(data)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(json.loads(response.content)['module']['holidayCalendar'], json.loads(preview.content)['holidayCalendar'])
        self.assertEqual(str(query("SELECT end_date FROM curriculum.modules WHERE module_catalogue_id='M1'")[0][0]), '2031-06-01')
        self.assertEqual(choices(), [('M1','U31','exclude')])
        # Existing behavior only reports already-stale calendars; no Teams mutation.
        caps['stale_teams_calendar_modules'].assert_called_once_with(['M1'])
        caps['notify_staff_assignment_change'].assert_not_called()

    def test_proposed_settings_reject_newly_ineligible_holiday_without_writes(self):
        data = self.data('H', calendarPolicy={'country': 'GB', 'observePublicHolidays': False})
        before = query('SELECT * FROM curriculum.modules ORDER BY module_catalogue_id')
        self.assertEqual(self.preview(data).status_code, 400)
        response, caps = self.save(data)
        self.assert_no_partial_save(before, response, caps)
        caps['save_module_authoring_structure'].assert_not_called()

    def test_explicit_country_overrides_new_parent_and_null_returns_to_inheritance(self):
        explicit = self.data('H', cohortId='C-US', groupId='G-US', calendarPolicy={'country': 'GB', 'observePublicHolidays': True})
        preview = self.preview(explicit)
        response, _ = self.save(explicit)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(json.loads(response.content)['module']['holidayCalendar'], json.loads(preview.content)['holidayCalendar'])
        self.assertEqual(query("SELECT calendar_country_code FROM curriculum.modules WHERE module_catalogue_id='M1'"), [('GB',)])
        inherited = self.data(calendar_policy=None)
        preview = self.preview(inherited)
        response, _ = self.save(inherited)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(json.loads(response.content)['module']['holidayCalendar'], json.loads(preview.content)['holidayCalendar'])
        self.assertEqual(query("SELECT calendar_country_code FROM curriculum.modules WHERE module_catalogue_id='M1'"), [(None,)])

    def test_aliases_and_empty_placement_dates_match_structure_retention(self):
        data = self.data(cohort_id='C-US', group_id='G-US', calendar_policy=None, startDate=None, endDate='')
        preview = self.preview(data)
        response, _ = self.save(data)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(json.loads(response.content)['module']['holidayCalendar'], json.loads(preview.content)['holidayCalendar'])
        self.assertEqual(query("SELECT cohort_id,group_id,start_date::text,end_date::text FROM curriculum.modules WHERE module_catalogue_id='M1'"), [('C-US','G-US','2030-01-01','2030-06-01')])

    def test_invalid_placement_is_rejected_before_structure_writer(self):
        for fields in ({'cohortId': 'missing'}, {'groupId': 'missing'}, {'cohortId': 'C-US'}, {'groupId': 'G-US'}, {'programmeId': 'other'}):
            with self.subTest(fields=fields):
                data = self.data('H', **fields)
                before = query('SELECT * FROM curriculum.modules ORDER BY module_catalogue_id')
                self.assertEqual(self.preview(data).status_code, 400)
                response, caps = self.save(data)
                self.assert_no_partial_save(before, response, caps)
                caps['save_module_authoring_structure'].assert_not_called()

    def test_group_change_within_same_cohort_preserves_decisions(self):
        data = self.data('H', groupId='G2')
        preview = self.preview(data)
        response, _ = self.save(data)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(json.loads(response.content)['module']['holidayCalendar'], json.loads(preview.content)['holidayCalendar'])
        self.assertEqual(query("SELECT cohort_id,group_id FROM curriculum.modules WHERE module_catalogue_id='M1'"), [('C','G2')])

    def test_stale_combined_update_returns_409_without_writes(self):
        data = self.data(cohortId='C-US', groupId='G-US', expectedRevision='stale')
        before = query('SELECT * FROM curriculum.modules ORDER BY module_catalogue_id')
        response, caps = self.save(data)
        self.assert_no_partial_save(before, response, caps, status=409)
        caps['save_module_authoring_structure'].assert_not_called()

    def test_combined_writer_failure_rolls_back_placement_settings_and_decisions(self):
        before = query('SELECT * FROM curriculum.modules ORDER BY module_catalogue_id')
        response, caps = self.save(self.data(cohortId='C-US', groupId='G-US'), fail=True)
        self.assert_no_partial_save(before, response, caps)
        caps['save_module_authoring_structure'].assert_called_once()

    def test_country_reference_unavailable_returns_503_in_preview_and_save(self):
        data = self.data('H', title='Changed')
        before = query('SELECT * FROM curriculum.modules ORDER BY module_catalogue_id')
        with patch('curriculum_api.catalogue.infrastructure.calendar_country_reads.read_calendar_countries', side_effect=CalendarReferenceUnavailable('Reference temporarily unavailable')):
            self.assertEqual(self.preview(data).status_code, 503)
            response, caps = self.save(data)
        self.assert_no_partial_save(before, response, caps, status=503)

    def test_unsupported_country_remains_400_and_missing_calendar_is_503(self):
        for country, status in (('ZZ', 400), ('SA', 503)):
            with self.subTest(country=country):
                data = self.data('H', calendarPolicy={'country': country, 'observePublicHolidays': True})
                before = query('SELECT * FROM curriculum.modules ORDER BY module_catalogue_id')
                self.assertEqual(self.preview(data).status_code, status)
                response, caps = self.save(data)
                self.assert_no_partial_save(before, response, caps, status=status)

    def test_error_classification_preserves_conflict_and_client_contracts(self):
        for error, status in ((ValueError('Unsupported country'), 400),
                              (CalendarReferenceUnavailable('Reference unavailable'), 503),
                              (CalendarUnavailable('Calendar unavailable'), 503),
                              (ModuleCalendarConflict('newer'), 409)):
            self.assertEqual(calendar_decision_error(error, json_error).status_code, status)
