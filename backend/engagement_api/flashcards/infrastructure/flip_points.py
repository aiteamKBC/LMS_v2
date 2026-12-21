"""The points one card flip earns, read from the points rule.

Moved from engagement_api/views.py unchanged.
"""
from engagement_api.flashcards.domain.flashcard_values import FLASH_CARD_RULE_KEY
from engagement_api.models import PointsRule


def flash_card_points():
    """The award value flipping a card earns — driven by the points rule so
    the manager controls it from the Points Rules page. 0 if the rule is
    missing or switched off (a flip still works, it just earns nothing)."""
    rule = PointsRule.objects.filter(key=FLASH_CARD_RULE_KEY, active=True).first()
    return rule.points if rule else 0
