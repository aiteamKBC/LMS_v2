"""Owner-approved LA-05 data exceptions.

These constants classify retained records for reconciliation reporting only.
They are deliberately not authentication allowlists and must never bypass
canonical enrolment ownership, authorization, or cross-learner isolation.
"""

APPROVED_UUID_MISMATCHES = frozenset({
    (1162, 1540),
    (1177, 1493),
    (1206, 1510),
    (1210, 1490),
})

APPROVED_MISSING_PROFILE_ENROLMENT_IDS = frozenset({1524, 1541})

APPROVED_ORPHAN_LOGIN_ACCOUNT_IDS = frozenset({257, 360, 381, 427, 461, 477, 600})

APPROVED_INACTIVE_LOGIN_ACCOUNT_IDS = frozenset({599, 602})

# Aptem aliases are optional historical resolution aids, not canonical
# ownership. The six verified gaps remain unchanged by owner decision.
APPROVED_APTEM_ALIAS_GAP_COUNT = 6
