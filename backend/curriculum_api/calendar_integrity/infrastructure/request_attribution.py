"""Who started what is being recorded, read from the request context; and a new correlation id."""
from __future__ import annotations

import uuid

from curriculum_api.calendar_integrity.domain.integrity_vocabulary import (
    ORIGIN_MANUAL,
    ORIGIN_SCHEDULED,
    ORIGIN_SYSTEM,
    ORIGIN_USER_BACKGROUND,
)
from curriculum_api.calendar_integrity.domain.meeting_values import clean


def current_attribution(job_id='', trigger=''):
    """Who started what is being recorded, read from the request -- never guessed.

    * a signed-in person acting directly            -> manual_user
    * the LMS working inside a person's request     -> user_initiated_background
    * a job/worker with no person behind it         -> scheduled_automation
    * anything else                                 -> backend_system
    """
    from curriculum_api import versioning

    context = versioning.current_context()
    actor = versioning.current_actor()
    triggered = context.get('triggered_by') or {}
    kind = versioning.actor_type()
    initiated_by = {'email': clean(actor.get('email')), 'name': clean(actor.get('name'))}
    if kind == versioning.ACTOR_USER and initiated_by['email']:
        origin = ORIGIN_MANUAL
    elif clean(triggered.get('email')):
        origin = ORIGIN_USER_BACKGROUND
        initiated_by = {'email': clean(triggered.get('email')), 'name': clean(triggered.get('name'))}
    elif job_id or kind == versioning.ACTOR_JOB:
        origin = ORIGIN_SCHEDULED
        initiated_by = {'email': '', 'name': ''}
    else:
        origin = ORIGIN_SYSTEM
        initiated_by = {'email': '', 'name': ''}
    metadata = context.get('metadata') or {}
    return {
        'origin': origin,
        'initiatedBy': initiated_by,
        'trigger': clean(trigger) or clean(metadata.get('page_label')) or clean(metadata.get('request_path')),
        'jobId': clean(job_id),
    }


def new_correlation_id():
    return uuid.uuid4().hex
