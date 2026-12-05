from types import SimpleNamespace

from django.test import SimpleTestCase

from .views import _created_user_values, _monthly_sync_selection


def learner(learner_id, status):
    return SimpleNamespace(id=learner_id, programme_status=status)


class DeepDiveMonthlySyncSelectionTests(SimpleTestCase):
    def test_changed_status_still_occupies_a_monthly_slot(self):
        current = [learner(index, "Active") for index in range(1, 23)]
        excluded = [learner(index, "EnteredEpa") for index in range(23, 27)]
        pending = [learner(index, " Delivery " if index % 2 else "active") for index in range(31, 43)]
        learners = current + excluded + pending

        selected, remaining, slots = _monthly_sync_selection(
            learners, {item.id for item in current + excluded}, set(), {},
            {str(item.id) for item in current + excluded}, {},
        )

        self.assertEqual(slots, 4)
        self.assertEqual([item.id for item in selected], list(range(31, 35)))
        self.assertEqual(remaining, 8)

    def test_new_month_skips_other_statuses_and_stops_at_thirty(self):
        learners = [learner(index, "Delivery") for index in range(1, 33)]
        learners += [learner(33, "Withdrawn"), learner(34, "On break"), learner(35, "EnteredEpa")]

        selected, remaining, slots = _monthly_sync_selection(learners, set(), set(), {}, set(), {})

        self.assertEqual(slots, 30)
        self.assertEqual(len(selected), 30)
        self.assertEqual(remaining, 2)

        selected, remaining, slots = _monthly_sync_selection(
            learners, {item.id for item in selected}, set(), {},
            {str(item.id) for item in selected}, {},
        )
        self.assertEqual((selected, remaining, slots), ([], 2, 0))

    def test_unreviewed_previous_learners_mix_with_new_and_reviewed_never_return(self):
        previous = [learner(index, "Active") for index in range(1, 21)]
        reviewed = [learner(index, "Active") for index in range(21, 26)]
        new = [learner(index, "Delivery") for index in range(26, 61)]
        last_selected = {item.id: "2026-11" for item in previous + reviewed}

        selected, remaining, slots = _monthly_sync_selection(
            previous + reviewed + new, set(), {item.id for item in reviewed},
            last_selected, {str(item.id) for item in previous + reviewed}, {},
        )

        self.assertEqual(slots, 30)
        self.assertEqual([item.id for item in selected[:6]], [1, 26, 2, 27, 3, 28])
        self.assertEqual(len([item for item in selected if item.id in last_selected]), 15)
        self.assertEqual(remaining, 25)
        self.assertTrue(all(item.id not in {row.id for row in reviewed} for item in selected))

        selected_again, _, _ = _monthly_sync_selection(
            previous + reviewed + new, set(), {item.id for item in reviewed},
            {**last_selected, **{item.id: "2026-12" for item in selected}},
            {str(item.id) for item in previous + reviewed + selected}, {},
        )
        self.assertEqual([item.id for item in selected_again[:2]], [16, 41])

    def test_workbook_only_learner_is_not_new_sync_candidate(self):
        learners = [learner(1, "Active"), learner(2, "Delivery")]
        selected, remaining, slots = _monthly_sync_selection(
            learners, set(), set(), {}, {"1"}, {},
        )
        self.assertEqual([item.id for item in selected], [2])
        self.assertEqual((remaining, slots), (0, 30))

    def test_repeated_learner_has_a_new_monthly_record_identity(self):
        source = learner(42, "Active")
        november = _created_user_values(source, "2026-11")
        december = _created_user_values(source, "2026-12")

        self.assertEqual(november["identity_key"], "lms:2026-11:42")
        self.assertEqual(december["identity_key"], "lms:2026-12:42")
        self.assertNotIn("reviewed_by", december)
