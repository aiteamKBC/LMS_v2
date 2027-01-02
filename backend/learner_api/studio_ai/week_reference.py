"""Resolve teaching labels only inside the already-authorized navigation rail."""
import re

from old_otjh.service import ServiceError

LABEL = re.compile(r'^\s*week\s*[-–—]?\s*(\d{1,3})\b', re.I)
REFERENCE = re.compile(r'\bweek\s*[-–—]?\s*(\d{1,3})\b', re.I)
READING = re.compile(r'\breading\s+week\b', re.I)


def teaching_number(week):
    title = str(week.get('title') or '')
    if week.get('kind') == 'reading-week' or READING.search(title):
        return None
    match = LABEL.search(title)
    return int(match[1]) if match else None


def requested_week(question, weeks, module_id, selected):
    """None means no explicit reference; errors never fall back to a slot number.

    Delivery slots include welcomes, Reading Weeks and masterclasses. Their
    numbers cannot be substituted for the authored teaching label. Duplicate
    labels require clarification, even if one happens to be selected.
    """
    owned = [w for w in weeks if w['moduleId'] == module_id]
    numbers = {int(m[1]) for m in REFERENCE.finditer(question)}
    if READING.search(question):
        reading = [w for w in owned if w.get('kind') == 'reading-week' or READING.search(w.get('title', ''))]
        if numbers:
            reading = [w for w in reading if (m := REFERENCE.search(w.get('title', ''))) and int(m[1]) in numbers]
        elif selected in reading:
            return selected
        matches = reading
    elif numbers:
        if len(numbers) != 1:
            raise ServiceError('Please ask about one teaching week at a time.', 'ambiguous_week', 400)
        matches = [w for w in owned if teaching_number(w) in numbers]
    else:
        return None
    if len(matches) != 1:
        message = ('Please select the Reading Week you mean.' if READING.search(question)
                   else 'That teaching week is unavailable or ambiguous in your assigned module. Please select it from the week menu.')
        raise ServiceError(message, 'ambiguous_week' if matches else 'week_unavailable', 400)
    return matches[0]
