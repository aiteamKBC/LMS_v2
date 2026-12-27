"""Reserve a feedback invitation before contacting the mail provider."""
import re

from django.utils import timezone

from login import email_azure


UNCONFIRMED_MESSAGE = 'Email delivery is unconfirmed. Check the sent mailbox before contacting this recipient.'


def reserve_invitation(recipient, token_hash, expires_at):
    recipient.token_hash = token_hash
    recipient.token_expires_at = expires_at
    recipient.invite_status = 'uncertain'
    recipient.invitation_sent_at = None
    recipient.invitation_error = UNCONFIRMED_MESSAGE
    recipient.save(update_fields=[
        'token_hash', 'token_expires_at', 'invite_status', 'invitation_sent_at', 'invitation_error', 'updated_at',
    ])


def deliver_reserved_invitation(recipient, **message):
    """Persist a known outcome. A lost acknowledgement keeps this attempt excluded from retries."""
    try:
        sent, detail = email_azure.send_mail(**message)
    except Exception:
        return 'uncertain'
    detail = detail or ''
    declined = re.match(r'^graph (4\d\d):', detail)
    if not sent and not (detail.startswith('not-configured:') or (declined and declined[1] != '408')):
        return 'uncertain'
    status = 'sent' if sent else 'failed'
    now = timezone.now()
    type(recipient).objects.filter(pk=recipient.pk, token_hash=recipient.token_hash, invite_status='uncertain').update(
        invite_status=status, invitation_sent_at=now if sent else None, updated_at=now,
        invitation_error='' if sent else 'Email delivery failed. Retry this invitation.',
    )
    return status
