"""Week ids, programme name candidates, link inference and group counts; no I/O.

Moved from quiz_api/views.py unchanged.
"""
import json
import re


def _week_number_from_value(value):
    text = str(value or "").strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    week_match = re.search(r"\bweek\s*(\d+)\b", text, flags=re.IGNORECASE)
    if week_match:
        return int(week_match.group(1))
    compact_match = re.search(r"(?:^|[-_\s])w(?:eek)?[-_\s]*(\d+)(?:$|[-_\s])", text, flags=re.IGNORECASE)
    if compact_match:
        return int(compact_match.group(1))
    return None


def _build_week_id(programme_id, week_value):
    week_number = _week_number_from_value(week_value)
    if not programme_id or not week_number:
        return ""
    return f"week-training-module-{programme_id}-{week_number}"


def _is_int_like(value):
    return str(value or "").strip().isdigit()


def _program_candidates(programme):
    if not programme:
        return []

    cleaned = re.sub(r"\s+", " ", programme).strip()
    candidates = [cleaned]
    level_match = re.search(r"(?:level|lvl|l)\s*(\d+)", cleaned, flags=re.IGNORECASE)
    words = [word for word in re.findall(r"[A-Za-z]+", cleaned) if word.lower() not in {"level", "lvl"}]
    if words and level_match:
        initials = "".join(word[0].upper() for word in words[:2])
        candidates.append(f"{initials} L{level_match.group(1)}")
    return list(dict.fromkeys(candidates))


def _format_module_week_label(week_title, week_number):
    title = str(week_title or "").strip()
    if week_number in (None, ""):
        return title or "Untitled week"
    prefix = f"Week {week_number}"
    if title and title.lower() != prefix.lower():
        return f"{prefix} - {title}"
    return prefix


def _infer_quiz_module_link_ids(quiz, options, preferred_ids=None):
    """Modules a quiz is placed in through its real component links only.

    No guessing from the quiz's module/programme names or from a lone option:
    a quiz with no real link reads as not linked, so the screen never shows
    (and a save never persists) a placement nobody made.
    """
    if not options:
        return set()
    valid_ids = {str(option["id"]) for option in options}
    return {
        str(value or "").strip()
        for value in (preferred_ids or [])
        if str(value or "").strip()
    } & valid_ids


def _infer_quiz_component_link_ids(quiz, options):
    """Components whose own settings name this quiz (linkedQuizId).

    That key is a real author-made link (2,331 Main Programme components carry
    it without a quiz_component_links row). Title, week and module-name guesses
    were removed: they showed placements nobody made.
    """
    if not options:
        return set()
    quiz_id = str(quiz.id)
    return {
        option["id"]
        for option in options
        if str(option.get("linkedQuizId") or "").strip() == quiz_id
    }


def _distinct_group_count(options, selected_ids):
    """Distinct delivery groups (case-insensitive) assigned across the selected
    quiz components — this is the number the Quiz Workspace shows in its list."""
    names = set()
    for option in options:
        if str(option["id"]) not in selected_ids:
            continue
        for name in (option.get("groups") or []):
            cleaned = str(name).strip()
            if cleaned:
                names.add(cleaned.lower())
    return len(names)


def _distinct_assignment_group_count(options, selected_ids):
    names = set()
    for option in options:
        if str(option.get("id")) not in selected_ids:
            continue
        group_name = str(option.get("group") or "").strip()
        if group_name:
            names.add(group_name.lower())
        for name in (option.get("groups") or []):
            cleaned = str(name).strip()
            if cleaned:
                names.add(cleaned.lower())
    return len(names)


def _settings_link(settings_json):
    """(linkedQuizId, selectedGroupNames) from one component's settings, or None."""
    if isinstance(settings_json, str):
        try:
            settings_json = json.loads(settings_json or "{}")
        except json.JSONDecodeError:
            settings_json = {}
    if not isinstance(settings_json, dict):
        return None
    return str(settings_json.get("linkedQuizId") or "").strip(), settings_json.get("selectedGroupNames")


def _is_placeholder_training_value(value):
    text = (value or "").lower()
    return "test" in text or "delete" in text
