"""Progress Review signatures and the optional, separately approved summary."""
from collections import defaultdict
from copy import deepcopy
import hashlib
import json

from django.core.serializers.json import DjangoJSONEncoder
from django.utils import timezone

from coach_api.migrated_reviews import EDITABLE_STATUSES, meeting_summary_field

STATE_KEY = 'progressReviewCompletion'
SIGNATURE_NOTICE = (
    'Your signature confirms the answers in this form. The coach may record a later Meeting Summary '
    'as a separate dated addition.'
)


def summary_field(overlay):
    snapshot = getattr(overlay, 'template_snapshot', None) or {}
    if (snapshot.get('templateSource') or {}).get('family') not in {'PR', 'PR_SKILLS_RADAR'}:
        return None
    try:
        return meeting_summary_field(snapshot)
    except ValueError:
        # The existing summaryBinding response displays invalid legacy bindings.
        # An invalid binding must remain readable with its existing validation.
        return None


def saved_state(overlay):
    state = (getattr(overlay, 'meeting_intelligence', None) or {}).get(STATE_KEY) or {}
    return state if state.get('version') in {1, 2} else {}


def summary_addendum(overlay):
    from coach_api.migrated_reopening import revision_number

    addendum = saved_state(overlay).get('summaryAddendum')
    if isinstance(addendum, dict) and addendum.get('revision') == revision_number(overlay):
        return addendum
    return None


def can_add_summary(overlay):
    return bool(overlay and overlay.status in {'awaiting-signature', 'completed'}
                and saved_state(overlay) and summary_field(overlay)
                and not summary_addendum(overlay))


def signing_definition(overlay):
    field = summary_field(overlay)
    if not field or not field.get('mandatory'):
        return overlay.template_snapshot
    definition = deepcopy(overlay.template_snapshot)
    # The binding validator requires a single top-level text field.
    for section in definition['sections']:
        for item in section['fields']:
            if item['key'] == field['key']:
                item['mandatory'] = False
    return definition


def _hash(value):
    return hashlib.sha256(json.dumps(value, cls=DjangoJSONEncoder, sort_keys=True).encode()).hexdigest()


def signed_content_hash(overlay, *, include_summary=False):
    field = summary_field(overlay)
    if not field:
        raise ValueError('The signed Meeting Summary binding changed. Reopen the review for corrections.')
    key = field['key']
    return _hash({'definition': overlay.template_snapshot,
                  'answers': {k: v for k, v in (overlay.answers or {}).items()
                              if include_summary or k != key},
                  'progress': getattr(overlay, 'progress_snapshot', None),
                  'signatures': overlay.signature_requirements})


def begin_signing(overlay):
    if not summary_field(overlay):
        return False
    state = deepcopy(overlay.meeting_intelligence or {})
    state[STATE_KEY] = {'version': 2, 'submittedAt': timezone.now().isoformat(),
                       'signedContentHash': signed_content_hash(overlay, include_summary=True),
                       'signatureNotice': SIGNATURE_NOTICE}
    overlay.meeting_intelligence = state
    return True


def assert_signed_content(overlay):
    state = saved_state(overlay)
    if state and state.get('signedContentHash') != signed_content_hash(
            overlay, include_summary=state['version'] == 2):
        raise ValueError('The signed review answers changed. Reopen the review for corrections before continuing.')


def summary_saved(overlay):
    state = saved_state(overlay)
    field = summary_field(overlay)
    value = (overlay.answers or {}).get(field['key']) if field else None
    return bool(state.get('summarySavedAt') and isinstance(value, str) and value.strip()
                and state.get('summaryHash') == _hash(value))


def annotate_signoff(events, overlays, owner_email):
    """Add outstanding steps for the coach's submitted PRs in one signature query."""
    from coach_api.migrated_completion import required_roles
    from coach_api.models import MigratedReviewSignature

    pending = []
    for event in events:
        overlay = overlays.get(event.get('eventKey'))
        if (event.get('migratedForm') and event.get('status') == 'awaiting-signature'
                and overlay and overlay.event_key == event.get('formEventKey')
                and overlay.owner_email.strip().casefold() == owner_email.strip().casefold()
                and saved_state(overlay) and summary_field(overlay)):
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
        }


def add_summary(overlay, text, actor):
    """Save one approved addition for the active signed revision."""
    from coach_api.migrated_reopening import revision_number
    from coach_api.migrated_reviews import text_answer_limit

    if not can_add_summary(overlay):
        raise ValueError('A Meeting Summary addition is unavailable for this review.')
    limit = text_answer_limit(overlay.template_snapshot, summary_field(overlay))
    if not isinstance(text, str) or not text.strip() or (limit is not None and len(text) > limit):
        raise ValueError(f'Enter a Meeting Summary of at most {limit} characters.')
    assert_signed_content(overlay)
    state = deepcopy(overlay.meeting_intelligence or {})
    state[STATE_KEY]['summaryAddendum'] = {
        'text': text, 'savedAt': timezone.now().isoformat(), 'savedBy': actor,
        'revision': revision_number(overlay),
    }
    overlay.meeting_intelligence = state


def presentation(overlay):
    field = summary_field(overlay)
    state = saved_state(overlay)
    if not field or (not state and overlay.status not in EDITABLE_STATUSES):
        return None
    addendum = summary_addendum(overlay)
    return {'enabled': True, 'summaryFieldId': field['key'],
            'stage': 'completed' if overlay.status == 'completed' else
                     'preparing' if overlay.status in EDITABLE_STATUSES else 'awaiting-signatures',
            'summarySavedAt': state.get('summarySavedAt'), 'summarySavedBy': state.get('summarySavedBy'),
            'signatureNotice': state.get('signatureNotice', SIGNATURE_NOTICE),
            'canAddSummary': can_add_summary(overlay),
            'addendum': {key: addendum[key] for key in ('text', 'savedAt', 'savedBy')} if addendum else None}
