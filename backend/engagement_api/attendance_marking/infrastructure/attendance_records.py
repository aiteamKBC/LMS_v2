"""Write the attended/absent marks for a club meeting or an event.

Moved from engagement_api/views.py unchanged.
"""
from django.db import transaction
from engagement_api.helpers import json_error
from engagement_api.models import PointsRule
from engagement_api.permissions import actor_name
from engagement_api.services import grant_points


def _mark_attendance_records(request, payload, *, save_mark, rule_key, event_reference, reason, can_award=None):
    """Shared bulk-mark logic for club meetings and events.

    `save_mark(learner_id, learner_name, status)` upserts the attendance row
    and returns it. Points are only granted for 'present' marks, and only
    once per (rule, occurrence, learner) — `grant_points`'s own idempotency
    key handles a learner being re-marked present twice. Marking someone
    absent after they were present does not claw back a prior grant (that's
    a manual adjustment concern, same as everywhere else in this app).
    """
    records = payload.get('records')
    if not isinstance(records, list) or not records:
        return None, json_error('records must be a non-empty list.', status=400)

    marker = actor_name(request)
    saved = []
    with transaction.atomic():
        for record in records:
            learner_id = str(record.get('learnerId') or '').strip()
            learner_name = (record.get('learnerName') or '').strip()
            status = record.get('status')
            if not learner_id or status not in ('present', 'absent'):
                continue
            attendance = save_mark(learner_id, learner_name, status, marker)
            saved.append(attendance)
            if status == 'present' and (can_award is None or can_award(learner_id)):
                try:
                    grant_points(
                        rule_key, learner_id, learner_name,
                        event_reference=event_reference(learner_id),
                        awarded_by=marker, source_type='attendance',
                        reason=reason,
                    )
                except PointsRule.DoesNotExist:
                    pass
    return saved, None
