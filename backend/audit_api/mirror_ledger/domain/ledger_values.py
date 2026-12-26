"""Pure values of the Last_audit OTJ ledger: month maps, integer and hour conversion, string lists, content URLs, activity categories and activity/attendance references; no I/O.

Moved from audit_api/last_audit_ledger_views.py unchanged.
"""
import json
import re
from urllib.parse import parse_qs, urlparse

from audit_api.last_audit_ledger_views import _has_quiz, _has_reading


_MONTH_KEY_RE = re.compile(r"^\d{4}-\d{2}$")


def _month_number_map(value):
    """A {"YYYY-MM": hours} JSON map as plain floats. Aptem's monthly plan
    arrives as jsonb (Decimals) or as a JSON string depending on the driver."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return {}
    if not isinstance(value, dict):
        return {}
    result = {}
    for month, hours in value.items():
        if not _MONTH_KEY_RE.match(str(month)):
            continue
        try:
            result[str(month)] = round(float(hours), 2)
        except (TypeError, ValueError):
            continue
    return result


def _as_int(value, *, default=None, minimum=None, maximum=None):
    if value in (None, ""):
        return default
    parsed = int(value)
    if minimum is not None and parsed < minimum:
        raise ValueError(f"value must be at least {minimum}")
    if maximum is not None and parsed > maximum:
        raise ValueError(f"value must be at most {maximum}")
    return parsed


def _hours(seconds):
    if seconds is None:
        return None
    return round(float(seconds) / 3600, 2)


def _string_list(value):
    if isinstance(value, list):
        return [str(item) for item in value if item not in (None, "")]
    if value in (None, ""):
        return []
    return [str(value)]


def _activity_content_url(video_url, reading_url, reading_type=None, audio_url=None):
    """Return browser-renderable content, unwrapping PDF-only Office URLs.
    Audio activities carry their player URL only inside raw->audio->iframe_url
    — callers pass it as ``audio_url`` (all 702 audio rows have NO other URL)."""
    if video_url:
        return video_url
    if audio_url and not reading_url:
        return audio_url
    if not reading_url or str(reading_type or "").strip().lower() != "pdf":
        return reading_url
    try:
        parsed = urlparse(reading_url)
        if parsed.netloc.lower() != "view.officeapps.live.com":
            return reading_url
        source = parse_qs(parsed.query).get("src", [None])[0]
        if source and urlparse(source).scheme in ("http", "https"):
            return source
    except (TypeError, ValueError):
        pass
    return reading_url


def _category(activity_type):
    value = (activity_type or "activity").strip()
    return "reading+quiz" if value.lower() == "reading+quiz" else value.lower()


def _activity_category(row):
    # The source type/content is authoritative.  A recorded lesson can contain
    # "PPT" or "PowerPoint" in its title while still being a real video (for
    # example, a tutor presenting slides).  Inferring the category from that
    # word made those lessons disappear from the media-duration workflow.
    category = _category(row.get("activity_type"))
    if category != "reading+quiz":
        return category
    has_reading = _has_reading(row)
    has_quiz = _has_quiz(row)
    if has_reading and has_quiz:
        return "reading+quiz"
    if has_reading:
        return "reading"
    if has_quiz:
        return "quiz"
    return category


def _activity_ref(group_id, activity_id):
    return f"la:{group_id}:{activity_id}"


def _attendance_ref(source_key):
    return f"att:{source_key}"


def _parse_activity_ref(value):
    """Return ``(group_id, activity_id)``; group is optional for numeric IDs."""
    raw = str(value or "").strip()
    if raw.startswith("la:"):
        parts = raw.split(":")
        if len(parts) != 3:
            raise ValueError("invalid Last_audit activity reference")
        return int(parts[1]), int(parts[2])
    return None, int(raw)


def _grouped(participants):
    """Nest participants under their cohort so the UI can show them grouped."""
    buckets, order = {}, []
    for p in participants:
        key = (p.get("group_id"), p.get("group_name"))
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(p)
    return [{"group_id": k[0], "group_name": k[1],
             "participant_count": len(buckets[k]), "participants": buckets[k]}
            for k in order]
