from types import SimpleNamespace

from django.test import SimpleTestCase

from .views import _monthly_sync_selection


def learner(learner_id, status):
    return SimpleNamespace(id=learner_id, programme_status=status)


class DeepDiveMonthlySyncSelectionTests(SimpleTestCase):
    def test_tops_up_only_active_or_delivery_to_thirty(self):
        current = [learner(index, "Active") for index in range(1, 23)]
        excluded = [learner(index, "EnteredEpa") for index in range(23, 31)]
        pending = [learner(index, " Delivery " if index % 2 else "active") for index in range(31, 43)]
        learners = current + excluded + pending

        selected, remaining, slots = _monthly_sync_selection(
            learners, {str(item.id) for item in current + excluded},
            {item.id for item in current + excluded}, {},
        )

        self.assertEqual(slots, 8)
        self.assertEqual([item.id for item in selected], list(range(31, 39)))
        self.assertEqual(remaining, 4)

    def test_new_month_skips_other_statuses_and_stops_at_thirty(self):
        learners = [learner(index, "Delivery") for index in range(1, 33)]
        learners += [learner(33, "Withdrawn"), learner(34, "On break"), learner(35, "EnteredEpa")]

        selected, remaining, slots = _monthly_sync_selection(learners, set(), set(), {})

        self.assertEqual(slots, 30)
        self.assertEqual(len(selected), 30)
        self.assertEqual(remaining, 2)

        selected, remaining, slots = _monthly_sync_selection(
            learners, {str(item.id) for item in selected}, {item.id for item in selected}, {},
        )
        self.assertEqual((selected, remaining, slots), ([], 2, 0))
