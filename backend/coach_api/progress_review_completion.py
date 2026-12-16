"""Progress Review signing before the coach's final Meeting Summary.

Only newly submitted LMS continuations opt in. Historical signed/completed
reviews and MCM/PSP retain their existing lifecycle. Call writes under row locks.
"""
from collections import defaultdict
from copy import deepcopy
import hashlib
import json

from django.core.serializers.json import DjangoJSONEncoder
from django.utils import timezone

from .migrated_reviews import EDITABLE_STATUSES, meeting_summary_field

STATE_KEY = 'progressReviewCompletion'
SIGNATURE_NOTICE = (
    'Your signature confirms the review answers and agreed actions. The coach may add '
    'or finalise the Meeting Summary afterwards without asking you to sign again. '
    'The summary is recorded separately from the answers you are signing.'
)


def summary_field(overlay):
    snapshot = getattr(overlay, 'template_snapshot', None) or {}
    if (snapshot.get('templateSource') or {}).get('family') not in {'PR', 'PR_SKILLS_RADAR'}:
        return None
    try:
        return meeting_summary_field(snapshot)
    except ValueError:
        # The existing summaryBinding response displays invalid legacy bindings.
        # They cannot opt in to deferred completion, but must remain readable.
        return None


def saved_state(overlay):
    state = (getattr(overlay, 'meeting_intelligence', None) or {}).get(STATE_KEY) or {}
    return state if state.get('version') == 1 else {}


def pending_summary(overlay):
    return bool(overlay and overlay.status == 'awaiting-signature' and saved_state(overlay)
                and summary_field(overlay))


def signing_definition(overlay):
    definition = deepcopy(overlay.template_snapshot)
    field = summary_field(overlay)
    if field:
        # The binding validator requires a single top-level text field.
        for section in definition['sections']:
            for item in section['fields']:
                if item['key'] == field['key']:
                    item['mandatory'] = False
    return definition


def _hash(value):
    return hashlib.sha256(json.dumps(value, cls=DjangoJSONEncoder, sort_keys=True).encode()).hexdigest()


def signed_content_hash(overlay):
    field = summary_field(overlay)
    if not field:
        raise ValueError('The signed Meeting Summary binding changed. Reopen the review for corrections.')
    key = field['key']
    return _hash({'definition': overlay.template_snapshot,
                  'answers': {k: v for k, v in (overlay.answers or {}).items() if k != key},
                  'progress': getattr(overlay, 'progress_snapshot', None),
                  'signatures': overlay.signature_requirements})


def begin_signing(overlay):
    if not summary_field(overlay):
        return False
    state = deepcopy(overlay.meeting_intelligence or {})
    state[STATE_KEY] = {'version': 1, 'submittedAt': timezone.now().isoformat(),
                       'signedContentHash': signed_content_hash(overlay),
                       'signatureNotice': SIGNATURE_NOTICE}
    overlay.meeting_intelligence = state
    return True


def assert_signed_content(overlay):
    if saved_state(overlay).get('signedContentHash') != signed_content_hash(overlay):
        raise ValueError('The signed review answers changed. Reopen the review for corrections before continuing.')


def summary_saved(overlay):
    state = saved_state(overlay)
    field = summary_field(overlay)
    value = (overlay.answers or {}).get(field['key']) if field else None
    return bool(state.get('summarySavedAt') and isinstance(value, str) and value.strip()
                and state.get('summaryHash') == _hash(value))


def annotate_signoff(events, overlays, owner_email):
    """Add outstanding steps for the coach's submitted PRs in one signature query."""
    from .migrated_completion import required_roles
    from .models import MigratedReviewSignature

    pending = []
    for event in events:
        overlay = overlays.get(event.get('eventKey'))
        if (event.get('migratedForm') and event.get('status') == 'awaiting-signature'
                and overlay and overlay.event_key == event.get('formEventKey')
                and overlay.owner_email.strip().casefold() == owner_email.strip().casefold()
                and pending_summary(overlay)):
            pending.append((event, overlay))
    if not pending:
        return

    signed = defaultdict(set)
    signatures = MigratedReviewSignature.objects.filter(overlay_id__in={overlay.pk for _, overlay in pending})
    for overlay_id, role in signatures.values_list('overlay_id', 'role'):
        signed[overlay_id].add(role)
    for event, overlay in pending:
        event['progressReviewSignoff'] = {
            'pendingRoles': [role for role in required_roles(overlay) if role not in signed[overlay.pk]],
            'summaryPending': not summary_saved(overlay),
        }


def accept_summary(overlay, actor):
    assert_signed_content(overlay)
    state = deepcopy(overlay.meeting_intelligence or {})
    value = (overlay.answers or {}).get(summary_field(overlay)['key'])
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Enter and save the Meeting Summary before completing this review.')
    state[STATE_KEY].update(summarySavedAt=timezone.now().isoformat(), summarySavedBy=actor,
                            summaryHash=_hash(value))
    overlay.meeting_intelligence = state


def completion_ready(overlay):
    if not saved_state(overlay):
        return True
    assert_signed_content(overlay)
    return summary_saved(overlay)


def presentation(overlay):
    field = summary_field(overlay)
    state = saved_state(overlay)
    if not field or (not state and overlay.status not in EDITABLE_STATUSES):
        return None
    accepted = summary_saved(overlay) if state else False
    return {'enabled': True, 'summaryFieldId': field['key'],
            'stage': 'completed' if overlay.status == 'completed' else
                     'preparing' if not state else 'awaiting-signatures' if accepted else 'awaiting-summary',
            'summarySavedAt': state.get('summarySavedAt'), 'summarySavedBy': state.get('summarySavedBy'),
            'signatureNotice': state.get('signatureNotice', SIGNATURE_NOTICE)}
