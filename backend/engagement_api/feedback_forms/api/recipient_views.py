"""Staff form recipients endpoint.

Moved from engagement_api/feedback.py unchanged.
"""
from django.http import JsonResponse
from engagement_api.feedback_forms.domain.record_payloads import (
    _recipient_lecture_summaries,
    _recipient_source_summaries,
)
from engagement_api.feedback_forms.domain.value_parsing import _clean
from engagement_api.feedback_forms.infrastructure.recipient_rows import (
    _add_assignment_email_status,
    _form_recipient_rows,
)
from engagement_api.helpers import json_error
from engagement_api.models import FeedbackForm
from engagement_api.module_feedback import MODULE_FORM_TYPES, sync_module_feedback
from engagement_api.permissions import require_staff
from engagement_api.review_feedback import EMPLOYER_REVIEW_FORM_TYPE
from engagement_api.sync_throttle import run_sync
from learner_api.models import EnrolmentUser


@require_staff
def form_recipients(request, pk):
    if request.method != 'GET':
        return json_error('Method not allowed.', status=405)
    try:
        form = FeedbackForm.objects.get(pk=pk)
    except FeedbackForm.DoesNotExist:
        return json_error('Feedback form not found.', status=404)
    grouping = request.GET.get('groupBy')
    if grouping in {'coach', 'day'}:
        if form.form_type not in {'post_mcm_review', 'post_progress_review', EMPLOYER_REVIEW_FORM_TYPE}:
            return json_error('This grouping is available for MCM and Progress Review feedback only.')
        try:
            page = max(int(request.GET.get('page', 1)), 1)
            page_size = min(max(int(request.GET.get('pageSize', 25)), 1), 100)
        except (TypeError, ValueError):
            return json_error('Page values must be integers.')
        if grouping == 'day':
            from engagement_api.recipient_daily import assignment_range, daily_mcm_recipients, report_date
            try:
                start, end = assignment_range(request.GET)
                day = _clean(request.GET.get('day'))
                if day:
                    report_date(day)
                day_page = max(int(request.GET.get('dayPage', 1)), 1)
            except (TypeError, ValueError) as exc:
                return json_error(str(exc))
        rows = _form_recipient_rows(form)
        if form.form_type == EMPLOYER_REVIEW_FORM_TYPE:
            # Only line manager deliveries belong in this report. Keep the
            # manager and the notification key pinned to each individual review.
            rows = [row for row in rows if row.get('recipientType') == 'employer']
        # One scoped scalar lookup, including both learner types. No ownership,
        # review history, assignment or response records are changed by this view.
        learner_ids = {row['learnerId'] for row in rows}
        coaches = {str(learner['id']): learner for learner in
                   EnrolmentUser.all_learners.filter(id__in=learner_ids).values('id', 'coach_name', 'coach_email')}
        if grouping == 'day':
            result = daily_mcm_recipients(
                rows, coaches, start=start, end=end, search=_clean(request.GET.get('search')),
                coach_key=_clean(request.GET.get('coach')), day=day, day_page=day_page,
                page=page, page_size=page_size,
            )
            _add_assignment_email_status(result['assignments'])
            return JsonResponse(result)
        from engagement_api.recipient_coaches import group_mcm_recipients
        result = group_mcm_recipients(
            rows, coaches, search=_clean(request.GET.get('search')),
            coach_key=_clean(request.GET.get('coach')), page=page, page_size=page_size,
        )
        _add_assignment_email_status(review for learner in result['learners'] for review in learner['reviews'])
        return JsonResponse(result)
    if form.form_type in MODULE_FORM_TYPES:
        run_sync('module', sync_module_feedback)
    rows = _form_recipient_rows(form)
    lectures = _recipient_lecture_summaries(rows)
    sources = _recipient_source_summaries(rows)
    source_key = _clean(request.GET.get('source'))
    default_first = request.GET.get('defaultSource') == 'first'
    if default_first and not source_key and sources and (len(sources) > 1 or sources[0]['type'] != 'manual'):
        source_key = sources[0]['key']
    if source_key:
        rows = [row for row in rows if row.get('sourceKey') == source_key]
    delivery_id = _clean(request.GET.get('deliveryId'))
    if delivery_id:
        try:
            selected_delivery_id = int(delivery_id)
        except (TypeError, ValueError):
            return json_error('Lecture must be a valid delivery id.')
        rows = [row for row in rows if row.get('deliveryId') == selected_delivery_id]
    search = _clean(request.GET.get('search')).casefold()
    if search:
        fields = ('learnerName', 'email', 'programme', 'sourceTitle', 'sourceSubtitle')
        rows = [row for row in rows if any(search in str(row.get(field, '')).casefold() for field in fields)]
    try:
        page = max(int(request.GET.get('page', 1)), 1)
        page_size = min(max(int(request.GET.get('pageSize', 50)), 1), 100)
    except (TypeError, ValueError):
        return json_error('Page values must be integers.')
    total = len(rows)
    start = (page - 1) * page_size
    page_rows = rows[start:start + page_size]
    _add_assignment_email_status(page_rows)
    return JsonResponse({
        'recipients': page_rows,
        'lectures': lectures,
        'sources': sources,
        **({'selectedSource': source_key} if default_first else {}),
        'total': total, 'page': page, 'pageSize': page_size,
    })
