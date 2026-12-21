"""Question, choice, form and section types the feedback forms accept, and the curriculum-scope errors; no I/O.

Moved from engagement_api/feedback.py unchanged.
"""
from engagement_api.module_feedback import MODULE_FORM_TYPES
from engagement_api.review_feedback import ALL_REVIEW_FORM_TYPES


QUALITY_DASHBOARD_HIDDEN_FORM_TITLE_PATTERN = r'\(\s*t\s*\)'
QUESTION_TYPES = {
    'short_text', 'long_text', 'yes_no', 'yes_no_link', 'single_choice', 'multiple_choice',
    'dropdown', 'rating', 'likert', 'number', 'date',
    'name', 'email', 'photo_upload',
}
CHOICE_TYPES = {'single_choice', 'multiple_choice', 'dropdown', 'likert'}
VERSIONED_FORM_TYPES = {'post_lecture', *ALL_REVIEW_FORM_TYPES, *MODULE_FORM_TYPES}
FORM_TYPES = {'general', 'attendee_feedback', 'post_lecture', 'post_event', 'event_rsvp', *ALL_REVIEW_FORM_TYPES, *MODULE_FORM_TYPES}
SECTION_ICONS = {
    'ri-file-list-3-line', 'ri-user-line', 'ri-book-open-line',
    'ri-star-line', 'ri-chat-3-line', 'ri-lightbulb-line',
    'ri-graduation-cap-line', 'ri-calendar-event-line', 'ri-heart-line',
}
EMPTY_ANSWERS = (None, '', [])


class CurriculumScopeUnavailable(RuntimeError):
    pass


def _module_scope_conflict(exc):
    return getattr(getattr(exc.__cause__, 'diag', None), 'constraint_name', None) == 'feedback_module_template_published_scope'
