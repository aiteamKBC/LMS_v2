"""Source placement and recovery regressions without app startup or a database."""
import copy
import unittest

from learner_api.course_catalogue_display import catalogue_display_context, read_export_placements
from learner_api import test_course_catalogue_no_db as fixtures
from learner_api.test_canonical_learning_no_db import adapter
from unittest.mock import Mock


class CourseDisplayTests(unittest.TestCase):
    def test_my_learning_keeps_an_authored_undated_section_out_of_upload_month(self):
        from learner_api.course_catalogue_display import display_schedule, retain_learner_schedule
        definition = {**self.definitions[0], 'source_section_ref': '12',
            'source_section_title': 'Unscheduled resources',
            'source_payload': {'created_at': '2026-03-20T10:00:00Z'}}
        before = copy.deepcopy(definition)
        item = catalogue_display_context([definition], [], preserve_undated_sections=True)[0]
        retain_learner_schedule(item, {'submitted_at': '2026-04-01T10:00:00Z'}, completed=True)
        self.assertEqual(display_schedule(item)['month'], 'undated')
        self.assertIsNone(display_schedule(item)['date'])
        self.assertEqual(item['source_section']['id'], '12')
        self.assertEqual(definition, before)
        self.assertEqual(catalogue_display_context([definition], [])[0]['_display_schedule']['month'], '2026-03')

    def test_my_learning_preserves_real_section_dates_and_unsectioned_upload_fallback(self):
        definitions = [
            {**self.definitions[0], 'source_section_ref': '12', 'source_section_title': 'Lecture 7/4/2026',
                'source_payload': {'created_at': '2026-03-20T10:00:00Z'}},
            {**self.definitions[2], 'source_payload': {'created_at': '2026-03-20T10:00:00Z'}},
        ]
        result = catalogue_display_context(definitions, [], preserve_undated_sections=True)
        self.assertEqual([item['_display_schedule']['month'] for item in result], ['2026-04', '2026-03'])

    def test_stored_section_identity_survives_different_upload_dates_and_missing_export(self):
        for index, row in enumerate(self.definitions[:2]):
            row.update(source_section_ref='12', source_section_title='Week 04: Delivery',
                       source_payload={'section_order': 6 if index == 0 else None,
                                       'component_order': index + 1, 'created_at': f'2026-09-{index + 1:02}'})
        before = copy.deepcopy(self.definitions)
        items = self.project([])
        self.assertEqual([item['source_section']['id'] for item in items[:2]], ['12', '12'])
        self.assertEqual([item['source_section']['order'] for item in items[:2]], [6, 6])
        self.assertEqual([item['source_section']['component_order'] for item in items[:2]], [1, 2])
        self.assertEqual(self.definitions, before)

    def test_conflicting_and_foreign_section_metadata_cannot_merge_owned_content(self):
        self.definitions[0].update(source_section_ref='1', source_section_title='Original')
        items = self.project([self.placement(10, 'Other', 2), self.placement(20, 'Foreign', course=99)])
        self.assertNotIn('source_section', items[0])
        self.assertNotIn('source_section', items[2])
        self.assertEqual(len(items), 4)

    def test_section_zero_is_not_a_real_week_and_linked_pair_inherits_exact_section(self):
        parent, quiz = self.definitions[:2]
        parent.update(source_section_ref='0', source_payload={'quiz_id': 10}, material_available=True)
        quiz.update(source_section_ref='7', source_section_title='Week 02: Principles',
                    source_payload={'activity_id': 10, 'section_order': 4, 'component_order': 2})
        items = self.project([])
        self.assertEqual(items[0]['source_section'], items[1]['source_section'])
        self.assertEqual(items[0]['source_section']['id'], '7')
        quiz['source_payload']['activity_id'] = 99
        self.assertNotIn('source_section', self.project([])[0])

    def setUp(self):
        self.scope = adapter(Mock())
        self.courses = [{'source_course_ref': '50', 'source_course_title': 'Course'}]
        self.definitions = [fixtures.CourseCatalogueTests.definition('50', ref)
                            for ref in ('material:10', 'quiz:10', 'material:20', 'material:30')]

    @staticmethod
    def placement(ident, title, order=1, kind='lesson', course=50):
        return {'course_id': course, 'component_id': ident, 'component_kind': kind,
                'section_id': str(order), 'section_order': str(order), 'section_title': title}

    def project(self, exports, records=()):
        definitions = catalogue_display_context(self.definitions, exports)
        return self.scope['recorded_course_items'](self.courses, definitions, records, include_catalogue=True)[0]

    def test_undated_components_recover_exact_source_month_and_london_week(self):
        items = self.project([self.placement(10, 'Lecture 17\\4\\26')])
        self.assertEqual(items[0]['date'], '2026-04-17')
        self.assertEqual(items[0]['month'], '2026-04')
        self.assertEqual(items[0]['week_start'], '2026-04-13')
        self.assertEqual(items[0]['section_title'], 'Lecture 17\\4\\26')
        self.assertEqual(items[1]['month'], 'undated')  # quiz:10 is distinct
        self.assertTrue(items[1]['date_needs_review'])

    def test_month_heading_does_not_invent_a_day(self):
        item = self.project([self.placement(10, 'March 2026')])[0]
        self.assertEqual(item['month'], '2026-03')
        self.assertIsNone(item['date'])
        self.assertIsNone(item['week_start'])

    def test_section_reference_places_components_missing_from_the_export_material_list(self):
        self.definitions[1]['source_section_ref'] = '2'
        item = self.project([self.placement(None, 'April 2026', 2)])[1]
        self.assertEqual(item['month'], '2026-04')
        self.assertIsNone(item['date'])
        self.assertEqual(item['section_title'], 'April 2026')
        self.assertFalse(item['completed'])

    def test_section_reference_is_scoped_to_the_owned_course(self):
        self.definitions[1]['source_section_ref'] = '2'
        item = self.project([self.placement(None, 'April 2026', 2, course=99)])[1]
        self.assertEqual(item['month'], 'undated')
        self.assertTrue(item['date_needs_review'])

    def test_conflicting_component_and_section_references_need_review(self):
        self.definitions[0]['source_section_ref'] = '2'
        item = self.project([self.placement(10, 'March 2026', 1),
                             self.placement(None, 'April 2026', 2)])[0]
        self.assertEqual(item['month'], 'undated')
        self.assertTrue(item['date_needs_review'])

    def test_verified_quiz_parent_supplies_placement_even_before_the_parent_in_source_order(self):
        parent, quiz = self.definitions[:2]
        parent.update(source_payload={'quiz_id': 10}, material_available=False)
        quiz['source_payload'] = {'activity_id': 10}
        self.definitions[:2] = [quiz, parent]
        before = copy.deepcopy(self.definitions)
        item = self.project([self.placement(10, 'Lecture 17/4/26')])[0]
        self.assertEqual((item['month'], item['date']), ('2026-04', '2026-04-17'))
        self.assertEqual(item['section_title'], 'Lecture 17/4/26')
        self.assertNotIn('source_material_activity_id', item)  # Placement does not invent content.
        self.assertEqual(self.definitions, before)

    def test_parent_does_not_overwrite_a_quizs_own_date_or_conflicting_sections(self):
        self.definitions[0]['source_payload'] = {'quiz_id': 10}
        self.definitions[1]['source_payload'] = {'activity_id': 10}
        exports = [self.placement(10, 'March 2026'), self.placement(10, 'April 2026', 2, kind='quiz')]
        self.assertEqual(self.project(exports)[1]['month'], '2026-04')
        exports.append(self.placement(10, 'May 2026', 3, kind='quiz'))
        item = self.project(exports)[1]
        self.assertEqual(item['month'], 'undated')
        self.assertTrue(item['date_needs_review'])

    def test_ambiguous_parent_date_and_unconfirmed_parent_links_remain_for_review(self):
        self.definitions[0]['source_payload'] = {'quiz_id': 10}
        self.definitions[1]['source_payload'] = {'activity_id': 10}
        item = self.project([self.placement(10, 'March 2026'), self.placement(10, 'April 2026', 2)])[1]
        self.assertEqual(item['month'], 'undated')
        self.assertTrue(item['date_needs_review'])
        self.definitions[0]['source_payload'] = {'quiz_id': 99}
        self.assertEqual(self.project([self.placement(10, 'March 2026')])[1]['month'], 'undated')

    def test_pre_month_section_and_its_confirmed_quiz_are_introduction(self):
        self.definitions[0].update(source_section_ref='1', source_payload={'quiz_id': 10})
        self.definitions[1]['source_payload'] = {'activity_id': 10}
        items = self.project([self.placement(None, 'Welcome resources', 1),
                              self.placement(20, 'March 2026', 2)])
        self.assertEqual([item['date_source'] for item in items[:2]], ['introduction', 'introduction'])

    def test_explicit_source_introduction_and_month_headings_work_without_export_members(self):
        for title, month, source in [('Introduction', 'undated', 'introduction'),
                                     ('March - 2026', '2026-03', 'section_month')]:
            with self.subTest(title=title):
                self.definitions[0]['source_section_title'] = title
                item = self.project([])[0]
                self.assertEqual((item['month'], item['date_source']), (month, source))
                self.assertIsNone(item['date'])

    def test_only_sections_before_first_dated_section_become_introduction(self):
        exports = [self.placement(10, 'Welcome resources', 1),
                   self.placement(20, 'March 2026', 2),
                   self.placement(30, 'Unscheduled follow-up', 3)]
        before = copy.deepcopy(exports)
        items = self.project(exports)
        self.assertEqual(items[0]['date_source'], 'introduction')
        self.assertEqual(items[2]['month'], '2026-03')
        self.assertEqual(items[3]['month'], 'undated')
        self.assertEqual(exports, before)

    def test_no_dated_section_or_ambiguous_order_does_not_guess_introduction(self):
        for exports in ([self.placement(10, 'Welcome', 1)],
                        [self.placement(10, 'Welcome', 1), self.placement(20, 'March 2026', 1)]):
            self.assertEqual(self.project(exports)[0]['date_source'], 'undated')

    def test_conflicting_placements_remain_for_review(self):
        item = self.project([self.placement(10, 'March 2026', 1),
                             self.placement(10, 'April 2026', 2)])[0]
        self.assertEqual(item['month'], 'undated')
        self.assertTrue(item['date_needs_review'])

    def test_foreign_course_and_unknown_component_kind_do_not_supply_dates(self):
        item = self.project([self.placement(10, 'March 2026', course=99),
                             self.placement(10, 'April 2026', kind='unknown')])[0]
        self.assertEqual(item['month'], 'undated')

    def test_course_month_overrides_display_without_rewriting_reporting_dates_scores_or_hours(self):
        record = fixtures.CourseCatalogueTests.record(reporting_month='2026-06',
            reporting_started_at='2026-06-03T10:00:00Z', achieved_score=8, total_score=10)
        before = copy.deepcopy(record)
        item = self.project([self.placement(10, 'March 2026')], [record])[0]
        self.assertEqual((item['month'], item['date']), ('2026-03', None))
        self.assertEqual((item['actual'], item['quiz_score'], item['completed']), (1, 8, True))
        self.assertEqual(record, before)

    def test_completed_and_unstarted_activities_keep_the_same_lecture_date(self):
        exports = [self.placement(10, 'Lecture 26/03/2026')]
        record = fixtures.CourseCatalogueTests.record(reporting_month='2026-10',
            reporting_started_at='2026-10-06T08:00:56Z')
        pending = self.project(exports)[0]
        completed = self.project(exports, [record])[0]
        for key in ('month', 'date', 'week_start', 'week_end'):
            self.assertEqual(completed[key], pending[key])
        self.assertEqual((completed['date'], completed['month']), ('2026-03-26', '2026-03'))
        self.assertTrue(completed['completed'])
        self.assertFalse(pending['completed'])

    def test_undated_section_uses_exact_original_upload_in_london_time(self):
        self.definitions[0]['source_payload'] = {'created_at': '2026-03-31T23:30:00Z'}
        record = fixtures.CourseCatalogueTests.record(reporting_month='2026-10',
            reporting_started_at='2026-10-06T08:00:56Z')
        item = self.project([], [record])[0]
        self.assertEqual((item['month'], item['date']), ('2026-04', '2026-04-01'))
        self.assertEqual(item['date_source'], 'original_created_at')
        self.assertEqual(record['reporting_month'], '2026-10')

    def test_export_upload_is_scoped_by_course_and_typed_activity(self):
        exports = [{**self.placement(10, 'Risk management'), 'original_created_at': '2026-08-07T08:46:56Z'},
                   {**self.placement(10, 'Risk management', course=99), 'original_created_at': '2026-09-01T00:00:00Z'}]
        items = self.project(exports)
        self.assertEqual(items[0]['month'], '2026-08')
        self.assertEqual(items[1]['month'], 'undated')  # quiz:10 has its own identity

    def test_upload_follows_confirmed_lecture_but_can_place_unresolved_sections(self):
        self.definitions[0]['source_payload'] = {'created_at': '2026-08-23 08:22:49'}
        item = self.project([self.placement(10, 'Lecture 12/8/26')])[0]
        self.assertEqual(item['date'], '2026-08-12')
        item = self.project([self.placement(10, 'March 2026', 1), self.placement(10, 'April 2026', 2)])[0]
        self.assertEqual(item['month'], '2026-08')
        self.assertEqual(item['date_source'], 'original_created_at')
        self.assertTrue(item['date_needs_review'])

    def test_verified_quiz_parent_schedule_precedes_its_upload_and_report_months(self):
        self.definitions[0]['source_payload'] = {'quiz_id': 10}
        self.definitions[1]['source_payload'] = {'activity_id': 10, 'created_at': '2026-08-23 08:22:49'}
        record = fixtures.CourseCatalogueTests.record(reporting_month='2026-10',
            sources=[{'source_system': 'old_lms', 'source_course_ref': '50', 'source_activity_id': 'quiz:10'}])
        item = self.project([self.placement(10, 'Lecture 12/8/26')], [record])[1]
        self.assertEqual(item['date'], '2026-08-12')
        self.assertTrue(item['completed'])

    def test_unresolved_source_dates_use_learner_execution_but_never_import_dates(self):
        record = fixtures.CourseCatalogueTests.record(reporting_month='2026-10',
            reporting_started_at='2026-10-06T08:00:56Z')
        self.definitions[0]['first_seen_at'] = '2026-10-01T00:00:00Z'
        for value in (None, 'not-a-date', '0000-00-00 00:00:00', '2026-02-30'):
            with self.subTest(value=value):
                self.definitions[0]['source_payload'] = {'created_at': value}
                item = self.project([], [record])[0]
                self.assertEqual(item['month'], '2026-10')
                self.assertEqual(item['date'], '2026-10-06')
                self.assertEqual(item['date_source'], 'learner_activity_record')
                self.assertTrue(item['completed'])
                self.assertEqual(self.project([])[0]['month'], 'undated')
        self.definitions[0]['source_payload'] = {'created_at': '2026-08-08'}
        item = self.project([{**self.placement(10, 'Resources'), 'original_created_at': '2026-08-07T00:00:00Z'}], [record])[0]
        self.assertEqual(item['date_source'], 'learner_activity_record')
        self.assertEqual(item['month'], '2026-10')

    def test_two_learners_can_place_same_undated_activity_in_different_months(self):
        before = copy.deepcopy(self.definitions)
        first = self.project([], [fixtures.CourseCatalogueTests.record(
            submitted_at='2026-03-31T23:30:00Z', reporting_month='2026-09')])[0]
        second = self.project([], [fixtures.CourseCatalogueTests.record(
            submitted_at='2026-05-09T12:00:00Z', reporting_month='2026-09')])[0]
        self.assertEqual((first['month'], first['date']), ('2026-04', '2026-04-01'))
        self.assertEqual(second['month'], '2026-05')
        self.assertEqual(self.project([])[0]['month'], 'undated')
        self.assertEqual(self.definitions, before)
        self.assertEqual((first['completed'], second['completed']), (True, True))
        self.assertEqual((first['actual'], second['actual']), (1, 1))

    def test_month_only_execution_does_not_invent_a_day_or_cross_course_identity(self):
        record = fixtures.CourseCatalogueTests.record(reporting_month='2026-06')
        item = self.project([], [record])[0]
        self.assertEqual(item['month'], '2026-06')
        self.assertIsNone(item['date'])
        self.assertIsNone(item['week_start'])
        other = fixtures.CourseCatalogueTests.record(course='99', reporting_month='2026-06')
        self.assertEqual(self.project([], [other])[0]['month'], 'undated')
        self.assertEqual(self.project([], [record])[1]['month'], 'undated')  # quiz:10 is distinct

    def test_completed_execution_wins_over_later_failed_attempt_without_losing_hours(self):
        done = fixtures.CourseCatalogueTests.record(submitted_at='2026-04-09T12:00:00Z')
        failed = fixtures.CourseCatalogueTests.record(ident=2, accepted=False, actual_seconds=0,
            activity_status='failed', submitted_at='2026-10-09T12:00:00Z')
        for records in ([done, failed], [failed, done]):
            item = self.project([], records)[0]
            self.assertEqual(item['month'], '2026-04')
            self.assertTrue(item['completed'])
            self.assertEqual(item['actual'], 1)

    def test_full_activity_title_can_supply_year_missing_from_section(self):
        self.definitions[0]['source_section_title'] = '31 Jan Lecture'
        self.definitions[0]['source_activity_title'] = '31 January 2025 - Lecture 2'
        self.definitions[0]['source_payload'] = {'created_at': '2025-02-06'}
        self.assertEqual(self.project([])[0]['date'], '2025-01-31')

    def test_intro_display_does_not_rewrite_historical_record(self):
        record = fixtures.CourseCatalogueTests.record(reporting_month='2026-06',
            reporting_started_at='2026-06-03T10:00:00Z')
        before = copy.deepcopy(record)
        item = self.project([self.placement(10, 'Welcome', 1),
                             self.placement(20, 'March 2026', 2)], [record])[0]
        self.assertEqual(item['date_source'], 'introduction')
        self.assertEqual(item['actual'], 1)
        self.assertEqual(record, before)

    def test_source_link_requires_exact_parent_and_inverse_quiz_link(self):
        parent, quiz = self.definitions[:2]
        parent.update(source_payload={'quiz_id': 10}, material_available=True)
        quiz['source_payload'] = {'activity_id': 10, 'quiz_id': 10}
        item = self.project([])[1]
        self.assertEqual(item['source_material_activity_id'], 'catalogue:50:material:10')
        self.assertFalse(item['can_open_material'])
        self.assertFalse(item['completed'])
        parent['source_payload']['quiz_id'] = 99
        self.assertNotIn('source_material_activity_id', self.project([])[1])
        parent['source_payload']['quiz_id'] = 10
        parent['material_available'] = False
        self.assertNotIn('source_material_activity_id', self.project([])[1])
        parent['source_course_ref'] = '60'
        parent['material_available'] = True
        self.assertNotIn('source_material_activity_id', self.project([])[0])

    def test_export_read_is_scoped_and_contains_no_material_content(self):
        query = Mock(return_value=[])
        read_export_placements(query, self.courses)
        sql, params = query.call_args.args
        self.assertEqual(params, [[50]])
        self.assertIn('course_id=ANY(%s)', sql)
        self.assertNotIn('content_html', sql)
        self.assertNotIn('quiz_definition', sql)

    def test_same_numeric_activity_keeps_its_own_course_month_and_progress(self):
        courses = [{'source_course_ref': str(i), 'source_course_title': f'Course {i}'} for i in (50, 60)]
        definitions = [fixtures.CourseCatalogueTests.definition(str(i), 'material:10') for i in (50, 60)]
        exports = [self.placement(10, 'Lecture 26/3/26', course=50),
                   self.placement(10, 'Lecture 19/8/26', course=60)]
        records = [fixtures.CourseCatalogueTests.record(ident=i, course=str(i), reporting_month='2026-10')
                   for i in (50, 60)]
        before = copy.deepcopy(records)
        items, subjects, _ = self.scope['recorded_course_items'](courses,
            catalogue_display_context(definitions, exports), records, include_catalogue=True)
        self.assertEqual([(i['group_id'], i['month'], i['completed']) for i in items],
                         [(50, '2026-03', True), (60, '2026-08', True)])
        self.assertEqual([s['accepted_hours'] for s in subjects], [1, 1])
        self.assertEqual(records, before)


if __name__ == '__main__':
    unittest.main()
