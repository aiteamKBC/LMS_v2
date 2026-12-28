"""Exercise learner and certificate rules without starting Django or accessing records."""
import unittest

from .activity_requirements import is_required_component, optional_video_fields, required_counts
from .review_required_activities import required_activity_fact


class OptionalVideoTests(unittest.TestCase):
    def test_exemption_is_bound_to_the_video_not_its_copy_or_other_content(self):
        settings = {'optionalVideoComponentId': 'v1'}
        self.assertEqual(optional_video_fields('v1', 'video', settings), {'optionalVideo': True})
        self.assertEqual(optional_video_fields('v2', 'video', settings), {})
        self.assertEqual(optional_video_fields('v1', 'reading', settings), {})
        self.assertEqual(optional_video_fields('v1', 'video', {'optionalVideoComponentId': True}), {})
        self.assertEqual(optional_video_fields(None, 'video', {}), {})

    def test_certificate_counts_exclude_optional_work_and_preserve_hours_and_history(self):
        videos = [{'type': 'video', 'expectedOtjh': 0.08, 'optionalVideo': True} for _ in range(3)]
        items = [{'component': video, 'completed': i == 0} for i, video in enumerate(videos)]
        self.assertEqual(required_counts(items), (0, 0))
        items.extend([{'component': {'type': 'video', 'expectedOtjh': 0.08}, 'completed': True},
                      {'component': {'type': 'quiz', 'expectedOtjh': 0}, 'completed': False},
                      {'required': True, 'completed': False}])
        self.assertEqual(required_counts(items), (2, 1))
        self.assertEqual([v['expectedOtjh'] for v in videos], [0.08] * 3)
        self.assertTrue(items[0]['completed'])

    def test_weekly_detail_and_course_counts_keep_unfinished_optional_videos(self):
        from .certificates import _component_activity_progress
        from .my_learning import assemble_cards
        from .weekly_learning import _weekly_component

        videos = [dict(componentId=str(i), component=f'Video {i}', moduleId='M', module='Course',
                       type='video', expectedOtjh=0.08, optionalVideo=i < 3) for i in range(4)]
        native = {'components': videos, 'quizAttempts': [],
                  'videoProgress': [{'componentId': '3', 'passed': True, 'kind': 'video'}]}
        row = _weekly_component(videos[0])
        self.assertTrue(row['optionalVideo'])
        self.assertEqual(row['expectedOtjh'], 0.08)
        progress = _component_activity_progress(native, videos, required_only=True)
        self.assertEqual((progress['trackableTotal'], progress['trackableDone']), (1, 1))
        metadata = dict(imported_courses={}, replacement_courses={}, replacement_settings={},
                        progress_transfers=[], activity_dates={}, previous_learning_groups={})
        cards, _ = assemble_cards(native, [{'id': 'M', 'title': 'Course'}], [], [], set(), set(),
                                  {}, metadata, [], {}, [], include_activity_items=True)
        card = cards[0]
        self.assertEqual((card['activityCount'], card['completedActivityCount']), (4, 1))
        self.assertEqual((card['requiredActivityCount'], card['completedRequiredActivityCount']), (1, 1))

    def test_review_counts_agree_with_the_badge_without_changing_legacy_rules(self):
        card = {'date': '2026-11-01', 'completed': True}
        video = {'type': 'video', 'expectedOtjh': 0.08, 'optionalVideo': True}
        self.assertFalse(is_required_component(video))
        self.assertIsNone(required_activity_fact(card, component=video))
        for normal in [{**video, 'type': 'assignment'}, {**video, 'optionalVideo': 'true'}]:
            self.assertTrue(is_required_component(normal))
            self.assertEqual(required_activity_fact(card, component=normal),
                             {'completed': True, 'dueDate': '2026-11-01'})
        self.assertTrue(required_activity_fact(card, legacy={'planned': 1, 'planned_hours_mapped': True}))
        self.assertIsNone(required_activity_fact(card, legacy={'planned': 1, 'planned_hours_mapped': False}))
