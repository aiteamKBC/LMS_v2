"""The question types quizzes accept, and how loose spellings map onto them."""

AI_GENERATION_QUESTION_TYPES = {
    "single_choice",
    "multiple_choice",
    "true_false",
    "matching",
    "image_matching",
    "keywords",
    "fill_gap",
    "ordering",
}


def normalise_question_type(value):
    """Map a loose question type spelling onto the canonical type name."""
    text = str(value or "single_choice").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "single": "single_choice",
        "singlechoice": "single_choice",
        "multi_choice": "multiple_choice",
        "multiple": "multiple_choice",
        "multiplechoice": "multiple_choice",
        "truefalse": "true_false",
        "true_false": "true_false",
        "fill_blank": "fill_gap",
        "fill_in_the_gap": "fill_gap",
        "fillinthegap": "fill_gap",
        "image": "image_matching",
        "imagematching": "image_matching",
        "match": "matching",
        "keyword": "keywords",
        "order": "ordering",
    }
    return aliases.get(text, text or "single_choice")
