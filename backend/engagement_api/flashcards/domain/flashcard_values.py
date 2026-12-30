"""Deck and card payloads, deck statuses, the flip points rule key and the week delivery key; no I/O.

Moved from engagement_api/views.py unchanged.
"""
import re


# ---------------------------------------------------------------------------
# Flash cards (gamification) — deck builder (programme -> module -> week),
# mirroring the quiz builder. A deck is a points-only game: it is authored and
# published here, but never injected into the training plan or progress/OTJH.
# ---------------------------------------------------------------------------

FLASH_CARD_RULE_KEY = 'flash_card_opened'
DECK_STATUSES = {'draft', 'published'}


def deck_to_dict(deck):
    return {
        'id': deck.id,
        'title': deck.title,
        'programmeId': deck.programme_id,
        'programme': deck.programme,
        'module': deck.module,
        'weekId': deck.week_id,
        'status': deck.status,
        'author': deck.author,
        'cardCount': deck.card_count,
        'aiGenerated': deck.ai_generated,
        'createdAt': deck.created_at.isoformat(),
        'updatedAt': deck.updated_at.isoformat(),
    }


def card_to_dict(card, *, include_answer=True):
    data = {
        'id': card.id,
        'question': card.question,
        'category': card.category,
        'difficulty': card.difficulty,
        'sortOrder': card.sort_order,
    }
    if include_answer:
        # Learner reads omit this — the answer is only ever returned by the
        # flip endpoint, after it records the flip.
        data['answer'] = card.answer
    return data


def _week_number_from_value(value):
    """Pull a week number out of '3', 'Week 3', 'w3', etc. (mirrors quiz_api)."""
    text = str(value or '').strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    match = re.search(r'\bweek\s*(\d+)\b', text, flags=re.IGNORECASE)
    if match:
        return int(match.group(1))
    match = re.search(r'(?:^|[-_\s])w(?:eek)?[-_\s]*(\d+)(?:$|[-_\s])', text, flags=re.IGNORECASE)
    if match:
        return int(match.group(1))
    return None


def _build_week_id(programme_id, week_value):
    """Same delivery-key format the quiz builder computes, so a deck targets the
    exact learners a quiz for that programme/week reaches."""
    week_number = _week_number_from_value(week_value)
    if not programme_id or not week_number:
        return ''
    return f'week-training-module-{programme_id}-{week_number}'


def _is_placeholder_training_value(value):
    text = (value or '').lower()
    return 'test' in text or 'delete' in text
