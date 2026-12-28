"""Current curriculum placement must not lose an already owned passive activity."""
from django.test import SimpleTestCase
from .test_home_assignment_ownership_no_db import HomeAssignmentOwnershipTests


class HomeContentOwnershipTests(SimpleTestCase):
    setUp = HomeAssignmentOwnershipTests.setUp
    selected = HomeAssignmentOwnershipTests.selected

    def content(self, kind='reading'):
        self.db.execute("UPDATE curriculum.components SET type=? WHERE id='LESSON'", [kind])

    def test_owned_passive_content_follows_current_week_once_without_rewriting_plan(self):
        for kind in ('reading', 'video', 'podcast', 'powerpoint', 'quiz'):
            with self.subTest(kind=kind):
                self.content(kind)
                self.assertIn('LESSON', self.selected())
        self.db.execute("INSERT INTO Learner.learner_training_plan_components VALUES(9,12,'LESSON',NULL)")
        self.assertEqual(self.selected().count('LESSON'), 1)
        self.assertEqual(self.db.execute('SELECT plan_week_id FROM Learner.learner_training_plan_components WHERE id=5').fetchone()[0], 11)

    def test_new_current_week_needs_no_duplicate_saved_component_or_week(self):
        self.content()
        self.db.execute('DELETE FROM Learner.learner_training_plan_weeks WHERE id=12')
        self.assertEqual(self.selected(), ['LESSON'])

    def test_other_learner_and_unowned_component_stay_excluded(self):
        self.content()
        self.assertNotIn('LESSON', self.selected(102))
        self.assertEqual(self.selected(999), [])

    def test_retired_component_is_not_reactivated(self):
        self.content()
        self.db.execute("UPDATE Learner.learner_training_plan_components SET retired_at='2026-12-01' WHERE id=5")
        self.assertNotIn('LESSON', self.selected())

    def test_retired_or_other_module_cannot_grant_ownership(self):
        self.content()
        self.db.execute("UPDATE Learner.learner_training_plan_modules SET retired_at='2026-12-01' WHERE id=10")
        self.assertNotIn('LESSON', self.selected())
        self.db.execute("UPDATE Learner.learner_training_plan_modules SET retired_at=NULL,curriculum_module_id='OTHER' WHERE id=10")
        self.assertNotIn('LESSON', self.selected())

    def test_inactive_or_foreign_saved_week_cannot_grant_ownership(self):
        self.content()
        self.db.execute("UPDATE curriculum.weeks SET status='inactive' WHERE id='OLD'")
        self.assertNotIn('LESSON', self.selected())
        self.db.execute("UPDATE curriculum.weeks SET status='active',module_catalogue_id='OTHER' WHERE id='OLD'")
        self.assertNotIn('LESSON', self.selected())
