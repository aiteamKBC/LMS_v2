"""Small plan-row values: the plan key, the activity's content link, its KSB map, a month
label and the date a row is shown on.
"""

import datetime
import json
import uuid
from urllib.parse import parse_qs, urlparse


def parse_plan_key(raw):
    """'plan:<uuid>' (or a bare uuid) -> canonical uuid string, else None."""
    text = str(raw or "").strip()
    if text.startswith("plan:"):
        text = text[5:]
    try:
        return str(uuid.UUID(text))
    except (ValueError, AttributeError):
        return None


def activity_content_url(video_url, reading_url, reading_type=None, audio_url=None):
    """Browser-renderable content URL, unwrapping PDF-only Office viewers.

    Shared by mirror rows (ledger_views) and plan rows so an identical
    catalogue material renders identically from both sources. Audio
    activities carry their player URL only in raw->audio->iframe_url —
    callers pass it as ``audio_url``.
    """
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


def _ksbs_dict(value):
    """jsonb can surface as dict or str depending on the driver adapter."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _month_label(month):
    try:
        return datetime.datetime.strptime(month, "%Y-%m").strftime("%B %Y")
    except (TypeError, ValueError):
        return month or "Not dated"


def _resolve_date(member_date, planned_date, anchor_date, calendar_month, week_slot):
    """Member override > activity date > month anchor + weeks > month 1st + weeks."""
    if member_date:
        return member_date
    if planned_date:
        return planned_date
    offset = datetime.timedelta(days=(max(int(week_slot or 1), 1) - 1) * 7)
    if anchor_date:
        return anchor_date + offset
    try:
        first = datetime.date.fromisoformat(f"{calendar_month}-01")
    except (TypeError, ValueError):
        return None
    return first + offset
