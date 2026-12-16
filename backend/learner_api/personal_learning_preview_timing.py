"""Signed preview timing acknowledgement with no persistence or learner credit."""
from django.utils import timezone
from .time_tracking import load_tracking_claims, _normalise_claimed_seconds


def checkpoint(context, payload):
    if context['mode'] == 'study':
        raise ValueError('Study sessions must use their persistent timing workflow.')
    claims, started = load_tracking_claims(payload.get('trackingToken'),
        activity_kind=payload.get('activityKind'), activity_id=payload.get('activityId'),
        learner_kind='personal', learner_id=context['id'], allow_expired=True)
    if claims.get('persistent'):
        raise ValueError('Reopen this preview to start an unsaved practice timer.')
    return {'sessionId': claims['sessionId'], 'trackingToken': payload['trackingToken'],
            'startedAt': claims['startedAt'], 'countingMode': claims['countingMode'],
            'savedSeconds': _normalise_claimed_seconds(payload.get('elapsedSeconds', 0)),
            'elapsedMilliseconds': max(0, int((timezone.now() - started).total_seconds() * 1000)),
            'persistent': False, 'preview': True}
