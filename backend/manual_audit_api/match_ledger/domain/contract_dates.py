"""Read signature dates out of contract text; no I/O.

Moved from manual_audit_api/match_ledger_views.py unchanged.
"""
import datetime
import re


def _normalise_contract_date(value):
    text = str(value or "").strip()
    if not text:
        return None
    iso_match = re.search(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", text)
    if iso_match:
        year, month, day = (int(part) for part in iso_match.groups())
    else:
        uk_match = re.search(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})(?!\d)", text)
        if not uk_match:
            return None
        day, month, year = (int(part) for part in uk_match.groups())
        if year < 100:
            year += 2000
    try:
        return datetime.date(year, month, day).isoformat()
    except ValueError:
        return None


def _contract_signature_dates_from_text(text):
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean:
        return {"learner_signed_date": None, "fully_signed_date": None}

    date_pattern = r"(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})"
    signature_section = clean[-3500:]
    markers = []
    for marker_pattern in (
        r"\bsignatures?\s*&\s*declarations?\b",
        r"\bsignatories\b",
        r"\bsignatures\b",
    ):
        markers.extend(re.finditer(marker_pattern, clean, flags=re.IGNORECASE))
    if markers:
        marker = max(markers, key=lambda item: item.start())
        signature_section = clean[marker.start(): marker.start() + 3500]

    learner_date = None
    for pattern in (
        rf"(?:apprentice|learner)\s*:?.{{0,220}}?\bdate\s*:?\s*{date_pattern}",
        rf"(?:apprentice|learner)\s*:?.{{0,220}}?{date_pattern}",
    ):
        match = re.search(pattern, signature_section, flags=re.IGNORECASE)
        if match:
            learner_date = _normalise_contract_date(match.group(1))
            if learner_date:
                break

    all_dates = [
        parsed for parsed in (_normalise_contract_date(match.group(1)) for match in re.finditer(date_pattern, signature_section))
        if parsed
    ]
    return {
        "learner_signed_date": learner_date,
        "fully_signed_date": max(all_dates) if all_dates else None,
    }


_NO_SIGNATURE_DATES = {"learner_signed_date": None, "fully_signed_date": None}
