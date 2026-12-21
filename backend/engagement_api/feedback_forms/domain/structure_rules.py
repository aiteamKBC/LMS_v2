"""Validate submitted sections/questions and learner answers; no I/O.

Moved from engagement_api/feedback.py unchanged.
"""
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils.dateparse import parse_date
from engagement_api.feedback_forms.domain.form_rules import (
    CHOICE_TYPES,
    EMPTY_ANSWERS,
    QUESTION_TYPES,
    SECTION_ICONS,
)
from engagement_api.feedback_forms.domain.value_parsing import _clean
from engagement_api.feedback_question_links import validate_question_link
from engagement_api.feedback_scoring import validate_analytics_settings


def _validated_sections(raw_sections, *, form_type=None, require_scores=False):
    if not isinstance(raw_sections, list) or not raw_sections:
        raise ValueError('Add at least one section.')
    cleaned = []
    for section_index, raw_section in enumerate(raw_sections):
        title = str(raw_section.get('title') or '').strip()
        if not title:
            raise ValueError(f'Section {section_index + 1} needs a title.')
        questions = raw_section.get('questions')
        if not isinstance(questions, list):
            raise ValueError(f'{title} must contain a questions list.')
        draw_count = raw_section.get('questionsPerDelivery')
        if draw_count == '':
            draw_count = None
        if draw_count is not None:
            if form_type != 'post_lecture':
                raise ValueError('Random question selection is available only for Live Sessions Feedback.')
            if type(draw_count) is not int or draw_count < 1 or draw_count > len(questions):
                raise ValueError(f'{title} must draw between 1 and {len(questions)} questions.')
        clean_questions = []
        for question_index, raw_question in enumerate(questions):
            kind = str(raw_question.get('type') or '').strip()
            text = str(raw_question.get('text') or '').strip()
            config = raw_question.get('config') or {}
            if kind not in QUESTION_TYPES:
                raise ValueError(f'Question {question_index + 1} has an unsupported type.')
            if form_type == 'attendee_feedback' and kind == 'photo_upload':
                raise ValueError('Online Event Feedback does not support photo uploads. Choose another question type.')
            if not text:
                raise ValueError(f'Question {question_index + 1} in {title} needs text.')
            if not isinstance(config, dict):
                raise ValueError(f'Question {question_index + 1} has invalid configuration.')
            if kind == 'yes_no_link':
                config = validate_question_link(config)
            if kind in CHOICE_TYPES:
                options = config.get('options')
                if not isinstance(options, list) or len([x for x in options if str(x).strip()]) < 2:
                    raise ValueError(f'Question "{text}" needs at least two options.')
                config['options'] = [str(x).strip() for x in options if str(x).strip()]
            if kind == 'rating':
                maximum = int(config.get('max', 5))
                if maximum not in (5, 10):
                    raise ValueError('Rating scales must be 1–5 or 1–10.')
                config = {**config, 'min': 1, 'max': maximum}
            try:
                validate_analytics_settings(kind, config, require_complete=require_scores)
            except ValueError as exc:
                raise ValueError(f'Question {question_index + 1} in {title}: {exc}') from exc
            clean_questions.append({
                'type': kind, 'text': text, 'required': bool(raw_question.get('required')),
                'helpText': str(raw_question.get('helpText') or '').strip(), 'config': config,
            })
        cleaned.append({
            'title': title,
            'icon': _clean(raw_section.get('icon')) if _clean(raw_section.get('icon')) in SECTION_ICONS else 'ri-file-list-3-line',
            'description': str(raw_section.get('description') or '').strip(),
            'questionsPerDelivery': draw_count,
            'questions': clean_questions,
        })
    return cleaned


def _valid_answer(question, value):
    if value in EMPTY_ANSWERS:
        return True
    config = question.config or {}
    if question.question_type in {'short_text', 'long_text', 'date'}:
        return isinstance(value, str) and (question.question_type != 'date' or parse_date(value) is not None)
    if question.question_type == 'name':
        return isinstance(value, dict) and all(isinstance(value.get(key, ''), str) for key in ('firstName', 'lastName'))
    if question.question_type == 'email':
        if not isinstance(value, str):
            return False
        try:
            validate_email(value)
            return True
        except ValidationError:
            return False
    if question.question_type == 'photo_upload':
        return isinstance(value, dict) and isinstance(value.get('uploadId'), str)
    if question.question_type == 'yes_no':
        return value in (True, False, 'yes', 'no')
    if question.question_type == 'yes_no_link':
        return type(value) is bool or (isinstance(value, str) and value in ('yes', 'no'))
    if question.question_type in {'single_choice', 'dropdown', 'likert'}:
        return isinstance(value, str) and value in config.get('options', [])
    if question.question_type == 'multiple_choice':
        return isinstance(value, list) and all(isinstance(v, str) and v in config.get('options', []) for v in value)
    if question.question_type == 'number':
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if question.question_type == 'rating':
        return isinstance(value, (int, float)) and config.get('min', 1) <= value <= config.get('max', 5)
    return False


def _answer_empty(question, value):
    if value in EMPTY_ANSWERS:
        return True
    if question.question_type == 'name':
        return not str(value.get('firstName', '')).strip() or not str(value.get('lastName', '')).strip()
    if question.question_type == 'email':
        return not str(value).strip()
    if question.question_type == 'photo_upload':
        return not value.get('uploadId')
    return False
