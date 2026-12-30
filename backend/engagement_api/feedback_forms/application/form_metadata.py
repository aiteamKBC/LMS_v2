"""Apply a staff payload's metadata and curriculum scope to a form.

Moved from engagement_api/feedback.py unchanged.
"""
from engagement_api.feedback_forms.domain.form_rules import FORM_TYPES
from engagement_api.feedback_forms.domain.value_parsing import (
    _clean,
    _curriculum_scope_changed,
    _dt,
    _same_identifier,
)
from engagement_api.feedback_forms.infrastructure.curriculum_scope import _curriculum_scope_options
from engagement_api.module_feedback import MODULE_FORM_TYPES
from engagement_api.review_feedback import ALL_REVIEW_FORM_TYPES


def _apply_curriculum_scope(form, payload):
    requested_type = _clean(payload.get('formType', form.form_type or 'general'))
    if requested_type not in FORM_TYPES:
        raise ValueError('Unsupported feedback form type.')
    form.form_type = requested_type
    if requested_type in {'general', 'attendee_feedback', 'post_event', 'event_rsvp', *ALL_REVIEW_FORM_TYPES}:
        form.delivery_scope = 'manual'
        for field in (
            'programme_id', 'programme_name', 'cohort_id', 'cohort_name',
            'group_id', 'group_name', 'module_catalogue_id', 'module_name',
        ):
            setattr(form, field, '')
        return

    requested_scope = _clean(payload.get('deliveryScope', form.delivery_scope))
    if requested_scope == 'manual':
        requested_scope = 'module' if _clean(payload.get('moduleCatalogueId', form.module_catalogue_id)) else 'all_modules'
    if requested_scope not in {'all_modules', 'module'}:
        raise ValueError('Choose whether feedback applies to all modules or one module.')
    form.delivery_scope = requested_scope
    if requested_scope == 'all_modules':
        for field in (
            'programme_id', 'programme_name', 'cohort_id', 'cohort_name',
            'group_id', 'group_name', 'module_catalogue_id', 'module_name',
        ):
            setattr(form, field, '')
        return

    scope_changed = form.pk is None or _curriculum_scope_changed(form, payload)
    if not scope_changed:
        return
    selected = {
        'programmeId': _clean(payload.get('programmeId')),
        'cohortId': _clean(payload.get('cohortId')),
        'groupId': _clean(payload.get('groupId')),
        'moduleCatalogueId': _clean(payload.get('moduleCatalogueId')),
    }
    if not all(selected.values()):
        raise ValueError('Choose a programme, cohort, group, and module for module-scoped feedback.')
    options = _curriculum_scope_options()
    programme = next((item for item in options['programmes'] if _same_identifier(item['id'], selected['programmeId'])), None)
    cohort = next((item for item in options['cohorts'] if _same_identifier(item['id'], selected['cohortId']) and _same_identifier(item['programmeId'], selected['programmeId'])), None)
    group = next((item for item in options['groups'] if _same_identifier(item['id'], selected['groupId']) and _same_identifier(item['cohortId'], selected['cohortId'])), None)
    module = next((item for item in options['modules'] if _same_identifier(item['id'], selected['moduleCatalogueId']) and _same_identifier(item['groupId'], selected['groupId'])), None)
    if not all((programme, cohort, group, module)):
        raise ValueError('The selected curriculum hierarchy is no longer valid. Refresh the options and try again.')
    form.programme_id, form.programme_name = programme['id'], programme['name']
    form.cohort_id, form.cohort_name = cohort['id'], cohort['name']
    form.group_id, form.group_name = group['id'], group['name']
    form.module_catalogue_id, form.module_name = module['id'], module['name']


def _apply_metadata(form, payload):
    title = str(payload.get('title', form.title) or '').strip()
    if not title:
        raise ValueError('Form name is required.')
    form.title = title
    form.description = str(payload.get('description', form.description) or '').strip()
    form.instructions = str(payload.get('instructions', form.instructions) or '').strip()
    _apply_curriculum_scope(form, payload)
    if form.form_type in MODULE_FORM_TYPES:
        form.start_date = form.due_date = None
    elif 'startDate' in payload:
        form.start_date = _dt(payload.get('startDate'))
    if form.form_type not in MODULE_FORM_TYPES and 'dueDate' in payload:
        form.due_date = _dt(payload.get('dueDate'))
    if form.start_date and form.due_date and form.due_date < form.start_date:
        raise ValueError('Due date must be after the start date.')
    if 'anonymousResponses' in payload:
        form.anonymous_responses = bool(payload['anonymousResponses'])
    if 'allowSaveContinue' in payload:
        form.allow_save_continue = bool(payload['allowSaveContinue'])
    if 'allowEditAfterSubmission' in payload:
        form.allow_edit_after_submission = bool(payload['allowEditAfterSubmission'])
