"""Meeting summary payload shape and defaults."""

from coach_api.meetings.domain.summaries import BRIEF_SUMMARY_ACTIONS
from coach_api.meetings.domain.summaries import BRIEF_SUMMARY_ACTION_TITLE
from coach_api.meetings.domain.summaries import BRIEF_SUMMARY_LIMITS
from coach_api.meetings.domain.summaries import compact_text
from coach_api.meetings.domain.summaries import normalize_meeting_summary_action
from coach_api.meetings.domain.summaries import normalized_summary_list
from coach_api.reviews.infrastructure.templates import resolve_review_display_title
from django.conf import settings


COACH_MEETING_SUMMARY_MODEL = getattr(settings, "OPENAI_MEETING_SUMMARY_MODEL", "") or getattr(settings, "OPENAI_MODEL", "gpt-6.1-terra")


# How much transcript the recap prompt may carry. The previous 18,000 was
# under an hour of speech, so a normal coaching meeting was summarised from
# its opening alone -- the agreed actions and next steps, which are stated at
# the end, never reached the model and nothing said so. This is still a
# fraction of the configured models' context windows (gpt-4.1-mini, gpt-5-mini)
# and the 5 MB upload ceiling above remains the hard input bound.
COACH_MEETING_SUMMARY_TRANSCRIPT_CHARS = 120_000


def default_meeting_summary_payload(event_type: str = "", review_template_id: str | None = None) -> dict:
    label = resolve_review_display_title(event_type, review_template_id)
    return {
        "title": f"{label} Recap",
        "overview": "",
        "keyPoints": [],
        "actions": [],
        "nextSteps": [],
        "support": [],
    }


def normalize_meeting_summary_payload(payload, event_type: str = "") -> dict:
    base = default_meeting_summary_payload(event_type)
    if not isinstance(payload, dict):
        return base
    if 'previousTargets' in payload:
        # Brief schema. Every list is bounded here, so a long model response
        # cannot reach the Review answer however the prompt is interpreted.
        # The richer and legacy shapes below keep their stored representation.
        summary = {
            'title': compact_text(payload.get('title'), 100) or base['title'],
            'overview': compact_text(payload.get('overview'), 220),
            'actions': [],
        }
        for key, (limit, item_limit) in BRIEF_SUMMARY_LIMITS.items():
            summary[key] = normalized_summary_list(payload.get(key), limit=limit, item_limit=item_limit)
        for item in payload.get('actions') or []:
            if not isinstance(item, dict):
                continue
            title = compact_text(item.get('title'), BRIEF_SUMMARY_ACTION_TITLE)
            if not title:
                continue
            status = compact_text(item.get('status'), 40)
            summary['actions'].append({
                'title': title,
                'owner': compact_text(item.get('owner'), 60) or 'Not agreed',
                'dueDate': compact_text(item.get('dueDate'), 40) or 'Not agreed',
                'status': status if status in {'Agreed', 'Proposed'} else 'Proposed',
                # Only an explicit flag marks a step as brought forward; an
                # absent or truthy-looking value never implies one did.
                'carriedOver': item.get('carriedOver') is True,
            })
            if len(summary['actions']) >= BRIEF_SUMMARY_ACTIONS:
                break
        return summary
    if 'strengths' in payload or 'developmentAreas' in payload:
        # The current schema carries source/response/feedback in each bullet.
        # Preserve complete sentences, including coach feedback at the end.
        # Legacy summaries below retain their historical representation.
        def text(value):
            return ' '.join(value.split()) if isinstance(value, str) else ''

        def items(value):
            return list(dict.fromkeys(text(item) for item in value if text(item))) if isinstance(value, list) else []

        summary = {key: items(payload.get(key)) for key in (
            'keyPoints', 'strengths', 'developmentAreas', 'agreedTargets', 'notAgreed', 'nextSteps', 'support')}
        summary.update(title=text(payload.get('title')) or base['title'], overview=text(payload.get('overview')),
                       actions=[])
        for item in payload.get('actions') or []:
            if not isinstance(item, dict) or not text(item.get('title')):
                continue
            status = text(item.get('status'))
            if status in {'Rejected', 'Declined', 'Withdrawn'}:
                summary['notAgreed'].append(f"{status}: {text(item['title'])}")
                continue
            summary['actions'].append({
                'title': text(item['title']), 'owner': text(item.get('owner')) or 'Not agreed',
                'dueDate': text(item.get('dueDate')) or 'Not agreed',
                'status': status if status in {'Agreed', 'Proposed'} else 'Proposed',
            })
        return summary
    has_agreed_targets = "agreedTargets" in payload
    title = compact_text(payload.get("title"), 100) or base["title"]
    overview = compact_text(payload.get("overview") or payload.get("summary"), 500)
    actions = []
    for item in payload.get("actions") or payload.get("agreedActions") or []:
        action = normalize_meeting_summary_action(item)
        if action:
            actions.append(action)
        if len(actions) >= (5 if has_agreed_targets else 6):
            break
    summary = {
        "title": title,
        "overview": overview,
        "keyPoints": normalized_summary_list(payload.get("keyPoints") or payload.get("discussionPoints"), limit=4 if has_agreed_targets else 6),
        "actions": actions,
        "nextSteps": normalized_summary_list(payload.get("nextSteps"), limit=3 if has_agreed_targets else 5),
        "support": normalized_summary_list(payload.get("support") or payload.get("supportNeeded"), limit=3 if has_agreed_targets else 4),
    }
    # Older summaries have no agreed-target field; preserve their existing display.
    if has_agreed_targets:
        summary["agreedTargets"] = normalized_summary_list(payload.get("agreedTargets"), limit=4, item_limit=220)
    return summary


def meeting_summary_transcript_excerpt(transcript_text: str) -> tuple[str, bool]:
    """The transcript the prompt carries, and whether anything was dropped.

    Returned rather than silently applied so callers can tell the coach that
    the recap was built from part of the meeting only.
    """
    excerpt = transcript_text[:COACH_MEETING_SUMMARY_TRANSCRIPT_CHARS]
    return excerpt, len(transcript_text) > len(excerpt)
