"""Recognise an Aptem Personal Support Plan review by its source type."""


def is_personal_support_plan(review_type):
    return str(review_type or "").strip().casefold() == "personal support plan"
