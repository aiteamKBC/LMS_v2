from types import SimpleNamespace

from django.test import SimpleTestCase

from .views import _monthly_sync_selection


def learner(learner_id, status):
    return SimpleNamespace(id=learner_id, programme_status=status)


class DeepDiveMonthlySyncSelectionTests(SimpleTestCase):
    def test_tops_up_across_statuses_to_thirty(self):
        current = [learner(index, "Active") for index in range(1, 23)]
        prior = [learner(index, "EnteredEpa") for index in range(23, 27)]
        pending = [learner(index, "Withdrawn" if index % 2 else "On break") for index in range(27, 39)]
        learners = current + prior + pending

        selected, remaining, slots = _monthly_sync_selection(
            learners, {str(item.id) for item in current + prior},
            {item.id for item in current + prior}, {},
        )

        self.assertEqual(slots, 4)
        self.assertEqual([item.id for item in selected], list(range(27, 31)))
        self.assertEqual(remaining, 8)

    def test_new_month_includes_other_statuses_and_stops_at_thirty(self):
        learners = [learner(1, "Withdrawn"), learner(2, "On break"), learner(3, "EnteredEpa")]
        learners += [learner(index, "Delivery") for index in range(4, 36)]

        selected, remaining, slots = _monthly_sync_selection(learners, set(), set(), {})

        self.assertEqual(slots, 30)
        self.assertEqual([item.id for item in selected], list(range(1, 31)))
        self.assertEqual(remaining, 5)

        selected, remaining, slots = _monthly_sync_selection(
            learners, {str(item.id) for item in selected}, {item.id for item in selected}, {},
        )
        self.assertEqual((selected, remaining, slots), ([], 5, 0))
