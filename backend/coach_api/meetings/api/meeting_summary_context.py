"""Read-only, bounded form context for transcript-led review summaries.

Callers supply an already-authorised form definition. Client values may replace
answers, never question text, role attribution, identity, or the form definition.
This module never saves answers or loads another review. The context building
lives in coach_api.meetings.application.meeting_summary_context; this module
parses request answers and re-exports the rest.
"""
import json

from coach_api.meetings.application.meeting_summary_context import (
    PROMPT_VERSION,
    CONTEXT_LIMIT,
    ANSWER_LIMIT,
    MAX_PREVIOUS_TARGETS,
    OUTCOME_LABELS,
    TEXT_TYPES,
    _text,
    previous_targets,
    build_review_context,
    context_fingerprint,
    context_for_calendar_record,
)

__all__ = [
    'PROMPT_VERSION',
    'CONTEXT_LIMIT',
    'ANSWER_LIMIT',
    'MAX_PREVIOUS_TARGETS',
    'OUTCOME_LABELS',
    'TEXT_TYPES',
    '_text',
    'previous_targets',
    'build_review_context',
    'context_fingerprint',
    'context_for_calendar_record',
    'request_answers',
]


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
