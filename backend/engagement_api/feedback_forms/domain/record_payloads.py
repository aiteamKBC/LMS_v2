"""Shape loaded questions, sections, assignments, response activity and recipient summaries for the UI; no I/O of its own.

Moved from engagement_api/feedback.py unchanged.
"""
from engagement_api.feedback_forms.domain.value_parsing import _iso
from engagement_api.module_feedback import MODULE_FORM_TYPES
from engagement_api.review_feedback import ALL_REVIEW_FORM_TYPES, EMPLOYER_REVIEW_FORM_TYPE


def _question_dict(question):
    return {
        'id': question.id, 'type': question.question_type,
        'text': question.question_text, 'required': question.required,
        'helpText': question.help_text, 'config': question.config or {},
        'sortOrder': question.sort_order,
    }


def _section_dict(section):
    return {
        'id': section.id, 'title': section.title, 'icon': section.icon,
        'description': section.description,
        'questionsPerDelivery': section.questions_per_delivery,
        'sortOrder': section.sort_order,
        'questions': [_question_dict(q) for q in section.questions.all()],
    }


def assignment_dict(assignment):
    return {
        'id': assignment.id, 'targetType': assignment.target_type,
        'targetId': assignment.target_id, 'assignedBy': assignment.assigned_by,
        'assignedAt': _iso(assignment.assigned_at), 'dueDate': _iso(assignment.due_date),
    }


def _response_activity(response, review_coaches=None):
    """List-only context from the response's own delivery/recipient, without syncing."""
    kind = response.form.form_type
    activity = {'kind': 'general', 'title': 'General feedback', 'date': None, 'tutorName': ''}
    if kind == 'attendee_feedback':
        activity.update(title=response.form.title)
    delivery = response.delivery if response.delivery_id else None
    if kind == 'post_lecture':
        activity.update(kind='lecture', title=(getattr(delivery, 'session_title', '') or 'Lecture details not recorded'),
                        date=_iso(getattr(delivery, 'starts_at', None)), tutorName=getattr(delivery, 'tutor_name', '') or '')
    elif kind in MODULE_FORM_TYPES:
        activity.update(kind='module', title=getattr(delivery, 'module_name', '') or 'Module details not recorded')
    elif kind in ALL_REVIEW_FORM_TYPES:
        field = 'employer_review_delivery' if kind == EMPLOYER_REVIEW_FORM_TYPE else 'review_delivery'
        review = getattr(response, field, None) if getattr(response, f'{field}_id', None) else None
        activity.update(kind='review', title=(getattr(review, 'review_name', '')
                                             or getattr(review, 'review_type', '') or 'Review details not recorded'),
                        date=_iso(getattr(review, 'completed_at', None)),
                        coachName=(review_coaches or {}).get(getattr(review, 'source_review_id', None), ''))
        if kind == EMPLOYER_REVIEW_FORM_TYPE and not response.form.anonymous_responses:
            activity['relatedLearnerName'] = getattr(review, 'learner_name', '') or ''
    elif kind in {'post_event', 'event_rsvp'}:
        event = None
        if kind == 'post_event' and getattr(response, 'event_recipient_id', None):
            event = response.event_recipient.event
        elif kind == 'event_rsvp' and getattr(response, 'rsvp_recipient_id', None):
            event = response.rsvp_recipient.campaign.event
        activity.update(kind='event', title=getattr(event, 'title', '') or 'Event details not recorded',
                        date=_iso(getattr(event, 'event_date', None)))
        if activity['date'] is None and getattr(event, 'date', ''):
            # Older events store a display date rather than a DateField. Keep
            # that recorded label without inventing/parsing a timestamp.
            activity['dateText'] = event.date
    return activity


def _response_assigned_at(response):
    """Recorded assignment time, independent of activity/response dates."""
    kind = response.form.form_type
    if kind == 'attendee_feedback' and response.event_recipient_id:
        return response.event_recipient.created_at
    if response.delivery_id:
        recipients = response.delivery.response_assignment_recipients
        return next((item.assigned_at for item in recipients
                     if str(item.enrolment_id) == str(response.enrolment_id)), None)
    field = 'employer_review_delivery' if kind == EMPLOYER_REVIEW_FORM_TYPE else 'review_delivery'
    if getattr(response, f'{field}_id', None):
        return getattr(getattr(response, field), 'assigned_at', None)
    if kind == 'post_event' and response.event_recipient_id:
        recipient = response.event_recipient
        campaign = next((item for item in recipient.event.response_assignment_campaigns
                         if item.form_id == response.form_id), None)
        # The event roster is shared by forms. Both the recipient and this
        # form's campaign must exist before the form is assigned to the person.
        dates = (recipient.created_at, campaign.created_at if campaign else None)
        return max(dates) if all(dates) else None
    if kind == 'event_rsvp' and response.rsvp_recipient_id:
        return response.rsvp_recipient.created_at
    if kind == 'general':
        dates = [item.assigned_at for item in response.form.response_assignments
                 if item.target_type == 'all_learners' or (
                     item.target_type == 'learner' and str(item.target_id) == str(response.enrolment_id))]
        return min(dates) if dates else None
    return None


def _recipient_source_summaries(rows):
    """Summarise assignment origins without coupling the UI to form types."""
    sources = {}
    for row in rows:
        key = row.get('sourceKey')
        if not key:
            continue
        source = sources.setdefault(key, {
            'key': key,
            'type': row.get('sourceType') or 'manual',
            'label': row.get('sourceLabel') or 'Assignment',
            'title': row.get('sourceTitle') or '',
            'subtitle': row.get('sourceSubtitle') or '',
            'startsAt': row.get('sourceStartsAt'),
            'assignedCount': 0,
            'responseCount': 0,
        })
        if source['type'] == 'lecture':
            source.update({
                'programmeId': row.get('programmeId') or '',
                'programmeName': row.get('programmeName') or '',
                'cohortId': row.get('cohortId') or '',
                'cohortName': row.get('cohortName') or '',
                'groupId': row.get('groupId') or '',
                'groupName': row.get('groupName') or '',
                'moduleCatalogueId': row.get('moduleCatalogueId') or '',
            })
        source['assignedCount'] += 1
        if row.get('responseStatus') == 'completed':
            source['responseCount'] += 1
    return sorted(
        sources.values(),
        key=lambda source: (source['startsAt'] or '', source['key']),
        reverse=True,
    )


def _recipient_lecture_summaries(rows):
    lectures = {}
    for row in rows:
        delivery_id = row.get('deliveryId')
        if delivery_id is None or row.get('sourceType') == 'module':
            continue
        lecture = lectures.setdefault(delivery_id, {
            'deliveryId': delivery_id,
            'occurrenceKey': row.get('occurrenceKey') or '',
            'sessionTitle': row.get('sessionTitle') or '',
            'moduleName': row.get('moduleName') or '',
            'startsAt': row.get('sessionStartsAt'),
            'assignedCount': 0,
            'responseCount': 0,
        })
        lecture['assignedCount'] += 1
        if row.get('responseStatus') == 'completed':
            lecture['responseCount'] += 1
    return sorted(
        lectures.values(),
        key=lambda lecture: (lecture['startsAt'] or '', lecture['deliveryId']),
        reverse=True,
    )


def _invitation_email_status(recipient):
    sent_at = _iso(recipient.invitation_sent_at) if recipient.invite_status == 'sent' else None
    status = 'uncertain' if recipient.invite_status == 'sent' and sent_at is None else recipient.invite_status
    return {'status': status, 'sentAt': sent_at}
