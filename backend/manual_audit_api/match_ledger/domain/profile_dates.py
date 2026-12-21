"""Validate and shape per-learner profile-date overrides; no I/O.

Moved from manual_audit_api/match_ledger_views.py unchanged.
"""
import datetime


# --- manual per-learner profile-date overrides --------------------------------
#
# Start / first-evidence / planned-end dates come from read-only shared sources
# (ILR + fetched evidence). The auditor can replace any of them per learner;
# the replacement is applied whenever the profile is served, so the journal
# header, the profile page, and the PDF all show the corrected date.

_PROFILE_DATE_FIELDS = ("start_date", "first_evidence_date", "planned_end_date")


def _profile_date_value(value, field):
    """None / '' clears the override; otherwise a strict ISO date."""
    if value in (None, ""):
        return None
    try:
        return datetime.date.fromisoformat(str(value).strip())
    except ValueError:
        raise ValueError(f"{field} must be YYYY-MM-DD")


def _profile_dates_payload(row):
    aptem_id, start, first_evidence, planned_end, updated_by, updated_at = row
    return {
        "aptem_id": aptem_id,
        "start_date": start.isoformat() if start else None,
        "first_evidence_date": first_evidence.isoformat() if first_evidence else None,
        "planned_end_date": planned_end.isoformat() if planned_end else None,
        "updated_by": updated_by,
        "updated_at": updated_at.isoformat() if updated_at else None,
    }
