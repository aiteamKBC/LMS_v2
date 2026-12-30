"""Match attendance sessions to recordings by date and course name; no I/O.

Moved from audit_api/learner_match_ledger_views.py unchanged.
"""
import html
import re


# --- attendance-session grouping + recording matching ----------------------
#
# An attendance key is ``<learner_id>_<YYYY-MM-DD>_<group>`` — e.g.
# ``471_2026-07-03_project_planning_and_control_ppc_andrew``. Two learners
# attended the *same* live session when the last two parts (date + group) match;
# the group text is spelled inconsistently across learners (``ray-project...``
# vs ``ray_project...`` vs ``Ray - Project ...``) so it's normalised first.
#
# The recording of that session lives as ordinary LMS lesson(s) whose *title*
# starts with the session date in ``D-M-YYYY`` form and names the course, e.g.
# ``26-6-2026 Project Planning & Control - Andrew Millington Part 1``. So a
# recording belongs to a session when its title-date equals the session date and
# its course name overlaps the session group. (Per-activity ``created_at`` /
# ``completed_at`` are upload / watch timestamps and don't identify the session.)
_ATT_KEY_RE = re.compile(r"^(\d+)_(\d{4}-\d{2}-\d{2})_(.+)$")
# A D-M-YYYY / D/M/YYYY date appearing ANYWHERE in a recording title. Some
# courses date-stamp the front ("26-6-2026 Project Planning…"), others the tail
# ("… Customer Experience - 17/7/2026"), so it is not start-anchored.
_TITLE_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})[-/](\d{1,2})[-/](\d{4})(?!\d)")
# Filler words that carry no course identity — dropped before comparing a
# session group against a recording's course name.
_TOKEN_STOP = {
    "and", "the", "of", "a", "an", "part", "parts", "session", "sessions",
    "recorded", "live", "lecture", "lesson", "qualification", "module",
    "group", "online",
}


def _norm_group(value):
    """Lower-case and collapse all non-alphanumerics to single spaces, so the
    ``-``/``_``/space/case spelling variants of a group name unify."""
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def _significant_tokens(text):
    """Meaningful word set of a group/course name (stop-words and bare numbers
    removed) — used to score whether a recording's course matches a session."""
    return {t for t in _norm_group(text).split() if t not in _TOKEN_STOP and not t.isdigit()}


def _parse_attendance_key(key):
    match = _ATT_KEY_RE.match(key or "")
    if not match:
        return None
    return match.group(1), match.group(2), match.group(3)


def _clean_title(title):
    """Un-escape HTML entities (``&amp;``) and drop zero-width spaces that some
    recording titles carry, so parsing/matching sees plain text."""
    return html.unescape(title or "").replace("​", " ")


def _title_session_date(title):
    """Parse the ``D-M-YYYY`` date somewhere in a recording's title into an ISO
    ``YYYY-MM-DD`` string (the live-session date), or None if absent."""
    match = _TITLE_DATE_RE.search(_clean_title(title))
    if not match:
        return None
    day, month, year = (int(part) for part in match.groups())
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


def _recording_course(title):
    """Strip the date and any ``Part N`` marker out of a recording title,
    leaving just the course/topic words for token matching."""
    text = _TITLE_DATE_RE.sub(" ", _clean_title(title))
    text = re.sub(r"(?i)\bpart\s*\d+\b", " ", text)
    return text.strip(" -–—")
