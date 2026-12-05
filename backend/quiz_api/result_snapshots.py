"""Pure historical-result projection. Never grade, fetch or mutate curriculum.

Adapters supply saved fields and optional legacy metadata. Presence of a saved
answer (including null/empty) is authoritative; missing fields alone fall back.
"""


def resolve_question_result(saved, current=None, answer_lookup=None):
    current = current or {}
    answer_lookup = answer_lookup or {}
    options = saved.get('answerOptions')
    if isinstance(options, list):
        # A captured option set must never be supplemented from live answers.
        answer_lookup = {str(a['id']): a.get('text', a.get('left', a.get('label', '')))
                         for a in options if isinstance(a, dict) and 'id' in a}
    else:
        options = None
        answer_lookup = {str(key): value for key, value in answer_lookup.items()}

    def labels(ids):
        if ids is None:
            return None
        values = ids if isinstance(ids, list) else [ids]
        if not values:
            return None
        # A database identifier is not an answer label. Historical attempts can
        # outlive an archived/deleted answer row; when no saved label exists,
        # leave the presentation unavailable instead of exposing the raw ID as
        # though it were verified quiz content.
        resolved = [answer_lookup.get(str(value)) for value in values]
        if any(value is None for value in resolved):
            return None
        return ', '.join(str(value) for value in resolved)

    def answer(text, alias, ids):
        if text in saved:
            return saved[text]
        if alias in saved:
            return saved[alias]
        return labels(saved.get(ids))

    def field(key, fallback, default=None):
        return saved[key] if key in saved and saved[key] is not None else current.get(fallback, default)

    return {
        'questionText': (saved.get('questionText') if saved.get('questionText') is not None
                         else saved.get('text') if saved.get('text') is not None
                         else current.get('text', '')),
        'type': field('type', 'type', ''),
        'possible': field('possible', 'possible'),
        'imageUrl': field('imageUrl', 'imageUrl', ''),
        'chosenText': answer('chosenText', 'chosenAnswer', 'chosenAnswerId'),
        'correctText': answer('correctText', 'correctAnswer', 'correctAnswerId'),
        'answerOptions': options,
        'correct': bool(saved.get('correct')),
        'earned': saved.get('earned'),
    }
