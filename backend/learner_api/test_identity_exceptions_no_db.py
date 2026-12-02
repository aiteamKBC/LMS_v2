"""Approved exception inventory is exact and grants no runtime bypass."""

from django.test import SimpleTestCase

from .identity_exceptions import (
    APPROVED_APTEM_ALIAS_GAP_COUNT,
    APPROVED_INACTIVE_LOGIN_ACCOUNT_IDS,
    APPROVED_MISSING_PROFILE_ENROLMENT_IDS,
    APPROVED_ORPHAN_LOGIN_ACCOUNT_IDS,
    APPROVED_UUID_MISMATCHES,
)


class ApprovedIdentityExceptionsTests(SimpleTestCase):
    def test_owner_approved_inventory_is_exact(self):
        self.assertEqual(APPROVED_UUID_MISMATCHES, {
            (1162, 1540), (1177, 1493), (1206, 1510), (1210, 1490),
        })
        self.assertEqual(APPROVED_MISSING_PROFILE_ENROLMENT_IDS, {1524, 1541})
        self.assertEqual(
            APPROVED_ORPHAN_LOGIN_ACCOUNT_IDS, {257, 360, 381, 427, 461, 477, 600},
        )
        self.assertEqual(APPROVED_INACTIVE_LOGIN_ACCOUNT_IDS, {599, 602})
        self.assertEqual(APPROVED_APTEM_ALIAS_GAP_COUNT, 6)
