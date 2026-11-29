"""Fresh review material from actual normalized readers in disposable PostgreSQL."""
from .module_calendar_postgresql import ModuleCalendarPostgreSQL, query
from curriculum_api.delivery_calendar import calendar_review_material, CalendarUnavailable


class CalendarReviewPostgreSQL(ModuleCalendarPostgreSQL):
    def setUp(self):
        super().setUp()
        query("UPDATE curriculum.modules SET calendar_country_code=NULL,observe_public_holidays=NULL")
        query("UPDATE curriculum.cohorts SET observe_public_holidays=true")
        query("UPDATE curriculum.calendar_countries SET is_supported=true,default_weekend_days='{Saturday,Sunday}' WHERE country_code='GB'")
        query("UPDATE curriculum.calendar_holidays SET start_date='2030-02-01',is_archived=false WHERE id='H'")

    def material(self):
        return calendar_review_material({'module_catalogue_id': 'M1', 'holidayCalendar': {'stale': True}})

    def test_definitions_and_archival_invalidate_even_excluded_holiday(self):
        first = self.material()
        query("UPDATE curriculum.calendar_holidays SET start_date='2030-01-31' WHERE id='H'")
        second = self.material()
        self.assertNotEqual(first, second)
        query("UPDATE curriculum.calendar_holidays SET is_archived=true WHERE id='H'")
        self.assertNotEqual(second, self.material())

    def test_module_and_cohort_decisions_and_effective_settings_are_material(self):
        first = self.material()
        query("INSERT INTO curriculum.module_calendar_holidays(module_catalogue_id,calendar_holiday_id,decision) VALUES ('M1','H','include')")
        second = self.material()
        self.assertNotEqual(first, second)
        query("UPDATE curriculum.cohort_calendar_holidays SET decision='include'")
        third = self.material()
        self.assertNotEqual(second, third)
        query("UPDATE curriculum.cohorts SET observe_public_holidays=false")
        self.assertNotEqual(third, self.material())

    def test_recreated_link_identity_does_not_invalidate_review(self):
        first = self.material()
        query('DELETE FROM curriculum.cohort_calendar_holidays')
        query("INSERT INTO curriculum.cohort_calendar_holidays(cohort_id,calendar_holiday_id,decision) VALUES ('C','H','exclude')")
        self.assertEqual(first, self.material())

    def test_international_snapshot_definition_change_invalidates_review(self):
        self.snapshot()
        query("UPDATE curriculum.modules SET calendar_country_code='US' WHERE module_catalogue_id='M1'")
        first = self.material()
        query("UPDATE curriculum.country_holiday_calendars SET holidays=jsonb_set(holidays,'{0,startDate}','\"2030-01-31\"')")
        self.assertNotEqual(first, self.material())

    def test_unavailable_snapshot_stops_review(self):
        query("UPDATE curriculum.modules SET calendar_country_code='US' WHERE module_catalogue_id='M1'")
        with self.assertRaises(CalendarUnavailable):
            self.material()

    def test_country_reference_is_fresh_inside_an_existing_read_scope(self):
        from curriculum_api.catalogue.infrastructure.cache_runtime import curriculum_read_scope
        from curriculum_api.catalogue.infrastructure.calendar_country_reads import calendar_countries
        with curriculum_read_scope():
            calendar_countries()
            first = self.material()
            query("UPDATE curriculum.calendar_countries SET default_weekend_days='{Friday,Saturday}' WHERE country_code='GB'")
            self.assertNotEqual(first, self.material())
            query("UPDATE curriculum.calendar_countries SET is_supported=false WHERE country_code='GB'")
            with self.assertRaises(CalendarUnavailable):
                self.material()
