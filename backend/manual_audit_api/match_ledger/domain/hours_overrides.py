"""Validate and shape per-learner planned/actual hours overrides; no I/O.

Moved from manual_audit_api/match_ledger_views.py unchanged.
"""
import math
import re


# --- manual per-learner planned/actual hours overrides -----------------------
#
# The Learner search table's Planned/Actual hours are aggregates computed from
# the synced mirror (ILR planned hours + mapped activity seconds). The auditor
# can replace either number per learner — for one month or for the all-months
# total (period '') — directly from that table. The replacements live in this
# manual-owned table so the mirror stays safe to truncate + re-sync.

_HOURS_PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _hours_override_value(value, field):
    """None / '' clears the override; otherwise a finite number 0..100000."""
    if value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a number")
    # NaN slips past plain range comparisons and would poison the JSON feed.
    if not math.isfinite(number):
        raise ValueError(f"{field} must be a finite number")
    if number < 0 or number > 100000:
        raise ValueError(f"{field} is out of range (0–100000 hours)")
    return round(number, 2)


def _hours_override_period(value):
    period = str(value or "").strip()
    if period and period != "undated" and not _HOURS_PERIOD_RE.match(period):
        raise ValueError("period must be '' (all months), 'undated', or YYYY-MM")
    return period


def _learner_hours_payload(row):
    aptem_id, period, planned, actual, not_accepted, updated_by, updated_at = row
    return {
        "aptem_id": aptem_id,
        "period": period,
        "planned_hours": float(planned) if planned is not None else None,
        "actual_hours": float(actual) if actual is not None else None,
        "not_accepted_hours": float(not_accepted) if not_accepted is not None else None,
        "updated_by": updated_by,
        "updated_at": updated_at.isoformat() if updated_at else None,
    }
