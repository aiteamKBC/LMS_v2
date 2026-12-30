"""Read forms and their history, detect publish conflicts, and replace or check a form's stored structure.

Moved from engagement_api/feedback.py unchanged.
"""
from engagement_api.feedback_forms.domain.structure_rules import _validated_sections
from engagement_api.feedback_question_links import validate_question_link
from engagement_api.feedback_scoring import validate_analytics_settings
from engagement_api.models import (
    FeedbackEmployerReviewDelivery,
    FeedbackForm,
    FeedbackQuestion,
    FeedbackReviewDelivery,
    FeedbackSection,
)
from engagement_api.module_feedback import MODULE_FORM_TYPES
from engagement_api.review_feedback import ALL_REVIEW_FORM_TYPES, EMPLOYER_REVIEW_FORM_TYPE


def _forms_queryset(*, current_only=False, prefetch=True):
    queryset = FeedbackForm.objects.all()
    if prefetch:
        queryset = queryset.prefetch_related('assignments', 'responses', 'sections__questions')
    if current_only:
        queryset = queryset.filter(is_current=True)
    return queryset.order_by('-updated_at')


def _form_has_history(form):
    return (
        form.responses.exists() or form.deliveries.exists()
        or (form.form_type == 'attendee_feedback' and form.attendee_recipients.exists())
        or FeedbackReviewDelivery.objects.filter(form=form).exists()
        or (form.form_type == EMPLOYER_REVIEW_FORM_TYPE and FeedbackEmployerReviewDelivery.objects.filter(form=form).exists())
    )


def _post_lecture_publish_conflict(form):
    if form.form_type not in {'post_lecture', *MODULE_FORM_TYPES}:
        return False
    conflict = FeedbackForm.objects.filter(
        form_type=form.form_type, delivery_scope=form.delivery_scope,
        is_current=True, status='published',
    ).exclude(pk=form.pk)
    if form.delivery_scope == 'module':
        conflict = conflict.filter(module_catalogue_id=form.module_catalogue_id)
    return conflict.exists()


def _review_publish_conflict(form):
    if form.form_type not in ALL_REVIEW_FORM_TYPES:
        return False
    return FeedbackForm.objects.filter(
        form_type=form.form_type, is_current=True, status='published',
    ).exclude(pk=form.pk).exists()


def _replace_structure(form, raw_sections):
    sections = _validated_sections(raw_sections, form_type=form.form_type, require_scores=form.status == 'published')
    form.sections.all().delete()
    for section_index, section_data in enumerate(sections):
        section = FeedbackSection.objects.create(
            form=form, title=section_data['title'], icon=section_data['icon'],
            description=section_data['description'],
            questions_per_delivery=section_data['questionsPerDelivery'],
            sort_order=section_index,
        )
        FeedbackQuestion.objects.bulk_create([
            FeedbackQuestion(
                section=section, question_type=q['type'], question_text=q['text'],
                required=q['required'], help_text=q['helpText'], config=q['config'],
                sort_order=question_index,
            )
            for question_index, q in enumerate(section_data['questions'])
        ])


def _validate_published_scoring(form):
    for question in FeedbackQuestion.objects.filter(section__form=form):
        if question.question_type == 'yes_no_link':
            validate_question_link(question.config or {})
        if form.form_type == 'attendee_feedback' and question.question_type == 'photo_upload':
            raise ValueError('Online Event Feedback does not support photo uploads. Choose another question type.')
        try:
            validate_analytics_settings(question.question_type, question.config or {}, require_complete=True)
        except ValueError as exc:
            raise ValueError(f'Complete scoring for "{question.question_text[:100]}": {exc}') from exc
