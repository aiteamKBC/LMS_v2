import unittest
from types import SimpleNamespace

from .mcm_display_case import NativeMcmIdentity, matches_native_mcm_case


class NativeMcmDisplayCaseTests(unittest.TestCase):
    def test_only_exact_imported_learner_and_native_form_can_match(self):
        identity = NativeMcmIdentity("synthetic-learner", 10, "review:synthetic:1", "instance-1")
        record = SimpleNamespace(pk=10, review_instance_id="instance-1")
        learner = SimpleNamespace(id="synthetic-learner")

        self.assertTrue(matches_native_mcm_case(record, learner, "aptem", identity.event_key, identity))
        self.assertFalse(matches_native_mcm_case(record, learner, "curriculum", identity.event_key, identity))
        self.assertFalse(matches_native_mcm_case(record, SimpleNamespace(id="other"), "aptem", identity.event_key, identity))
        self.assertFalse(matches_native_mcm_case(SimpleNamespace(pk=11, review_instance_id="instance-1"),
                                                 learner, "aptem", identity.event_key, identity))
        self.assertFalse(matches_native_mcm_case(SimpleNamespace(pk=10, review_instance_id="other"),
                                                 learner, "aptem", identity.event_key, identity))
        self.assertFalse(matches_native_mcm_case(record, learner, "aptem", "review:other:1", identity))
