"""Read-only, bounded form context for transcript-led review summaries.

Callers supply an already-authorised form definition. Client values may replace
answers, never question text, role attribution, identity, or the form definition.
This module never saves answers or loads another review.
"""
import hashlib
import json

from django.utils.html import strip_tags


PROMPT_VERSION = 'review-brief-v3'
CONTEXT_LIMIT = 24000
ANSWER_LIMIT = 2000
MAX_PREVIOUS_TARGETS = 3
OUTCOME_LABELS = {'achieved': 'Achieved', 'partial': 'Partly achieved',
                  'not-achieved': 'Not achieved', 'not-reviewed': 'Not reviewed'}
TEXT_TYPES = {'text', 'text_multiline', 'boolean', 'boolean_case_block',
              'list_item', 'date', 'number', 'numeric', 'rating', 'select', 'multi_select'}


def request_answers(request, options=None):
    """None means saved answers; an explicit null/empty answer clears context only."""
    if options is None:
        if request.content_type == 'application/json':
            try:
                options = json.loads(request.body or b'{}')
            except (ValueError, UnicodeDecodeError):
                raise ValueError('Invalid summary options.') from None
        else:
            raw = request.POST.get('reviewAnswers')
            try:
                options = {'reviewAnswers': json.loads(raw)} if raw is not None else {}
            except ValueError:
                raise ValueError('Invalid review answers.') from None
    if not isinstance(options, dict):
        raise ValueError('Invalid summary options.')
    answers = options.get('reviewAnswers')
    if 'reviewAnswers' in options and not isinstance(answers, dict):
        raise ValueError('reviewAnswers must be an object keyed by field id.')
    if answers is not None and len(answers) > 1000:
        raise ValueError('Too many review answers.')
    return answers


def _text(value):
    return ' '.join(strip_tags(str(value if value is not None else '')).split())


def previous_targets(definition=None):
    """The last review's agreed targets with the outcome the coach recorded.

    Outstanding targets are listed first because the list is truncated: the
    new action plan has to carry them forward, so the ones still open must
    never be the entries dropped. An unrecorded outcome counts as outstanding
    rather than achieved -- nothing here may imply completion the coach did
    not state. Both the native (``mcmPlanning``) and imported
    (``reviewPlanning``) payloads already carry this shape.
    """
    planning = (definition or {}).get('mcmPlanning') or (definition or {}).get('reviewPlanning') or {}
    if not isinstance(planning, dict):
        return []
    outcomes = planning.get('previousOutcomes')
    outcomes = outcomes if isinstance(outcomes, dict) else {}
    rows = []
    for target in planning.get('previousTargets') or []:
        if not isinstance(target, dict):
            continue
        focus = _text(target.get('focus'))[:300]
        evidence = _text(target.get('evidence'))[:300]
        if not focus and not evidence:
            continue
        outcome = outcomes.get(target.get('id'))
        outcome = outcome if outcome in OUTCOME_LABELS else 'not-reviewed'
        rows.append({'focus': focus, 'evidence': evidence,
                     'dueAt': _text(target.get('dueAt'))[:40],
                     **({'dueMonth': _text(target.get('dueMonth'))[:7]} if target.get('dueMonth') else {}),
                     'outcome': OUTCOME_LABELS[outcome],
                     'outstanding': outcome != 'achieved'})
    rows.sort(key=lambda row: not row['outstanding'])
    return rows[:MAX_PREVIOUS_TARGETS]


def build_review_context(definition=None, answers=None):
    """Include active questions, omit generated summaries, files and signatures.

    No author role is inferred from a field's respondent permissions: those are
    editing rights, not proof of who supplied an answer or accepted a target.
    """
    sections = (definition or {}).get('sections') or []
    rows, used, truncated = [], 0, False

    def walk(fields, section):
        nonlocal used, truncated
        for field in fields or []:
            config = field.get('configuration') or {}
            field_id = field.get('id')
            supplied = answers is not None and field_id in answers
            answer = answers[field_id] if supplied else field.get('answer')
            kind = field.get('fieldType')
            if (kind in TEXT_TYPES and config.get('semanticKey') != 'meeting_summary'
                    and field.get('visible') is not False and not config.get('hidden')
                    and _text(field.get('title')).casefold() != 'meeting summary'):
                value = None
                if isinstance(answer, (str, int, float, bool)):
                    value = _text(answer) if isinstance(answer, str) else answer
                elif isinstance(answer, list) and all(isinstance(v, (str, int, float, bool)) for v in answer):
                    value = ', '.join(_text(v) for v in answer)
                answer_truncated = isinstance(value, str) and len(value) > ANSWER_LIMIT
                if answer_truncated:
                    value = value[:ANSWER_LIMIT]
                row = {'question': _text(field.get('title'))[:1000],
                       'questionDetail': _text(config.get('description'))[:1000], 'section': section[:300],
                       'answer': value, 'answerSource': 'Coach draft' if supplied else 'Saved form',
                       'answerAuthor': 'Not verified', 'answerTruncated': answer_truncated}
                size = len(json.dumps(row, ensure_ascii=False))
                if used + size <= CONTEXT_LIMIT:
                    rows.append(row)
                    used += size
                else:
                    truncated = True
            if field.get('visible') is False or config.get('hidden'):
                continue
            if answer == 'yes' or answer is True:
                walk(field.get('yesFields'), section)
            elif answer == 'no' or answer is False:
                walk(field.get('noFields'), section)

    for section in sections:
        if section.get('enabled') is not False:
            walk(section.get('fields'), _text(section.get('title')))
    return {'questions': rows, 'truncated': truncated,
            'availability': 'available' if rows else 'No form questions available',
            'previousTargets': previous_targets(definition)}


def context_fingerprint(context):
    value = {'promptVersion': PROMPT_VERSION, 'form': context or build_review_context()}
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def context_for_calendar_record(record):
    """Optional saved questions for non-form generation, scoped to the booking.

    Explicit form requests pass their authorised definition/current answers
    instead. Archived calendar items without a Review remain transcript-only.
    """
    instance_id = getattr(record, 'review_instance_id', None)
    if isinstance(instance_id, str) and instance_id:
        from curriculum_api.review_management.infrastructure.instance_rows import get_review_instance
        from curriculum_api.review_management.application.instance_definitions import review_instance_form_definition
        instance = get_review_instance(instance_id)
        if (instance and instance.get('learner_id') == getattr(record, 'learner_profile_id', None)
                and str(instance.get('coach_email') or '').casefold() == str(getattr(record, 'owner_email', '')).casefold()
                and instance.get('calendar_event_id') == getattr(record, 'pk', None)):
            return build_review_context(review_instance_form_definition(instance))
        return build_review_context()
    event_key = getattr(record, 'event_key', '')
    if isinstance(event_key, str) and event_key.startswith('imported-review:'):
        from coach_api.models import ImportedReviewInstance
        from coach_api.migrated_reviews import render_sections
        overlay = ImportedReviewInstance.objects.filter(event_key=event_key,
<<<<<<< HEAD:backend/coach_api/meetings/api/meeting_summary_context.py
            learner_profile_id=record.learner_id, owner_email__iexact=record.owner_email).first()
=======
            learner_profile_id=record.learner_profile_id, owner_email__iexact=record.owner_email).first()
>>>>>>> 0dfd3406ad55ddced22b09809a80ee36cd89a32a:backend/coach_api/meeting_summary_context.py
        if overlay and overlay.template_snapshot:
            sections, _warnings = render_sections(overlay.template_snapshot, overlay.answers or {})
            return build_review_context({'sections': sections})
    return build_review_context()
