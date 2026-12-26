"""Send one message through Graph sendMail, with attachments and the console fallback.

Moved from login/email_azure.py unchanged.
"""
import httpx
import logging

from login.transactional_mail.domain.mail_errors import EmailNotConfigured, EmailSendError
from login.transactional_mail.domain.message_layout import BRAND_LOGO_CID
from login.transactional_mail.infrastructure.brand_logo import brand_logo_attachment
from login.transactional_mail.infrastructure.graph_token import (
    GRAPH_BASE,
    _HTTP_TIMEOUT,
    _access_token,
)
from login.transactional_mail.infrastructure.mail_settings import (
    is_configured,
    mail_config,
    missing_settings,
)

logger = logging.getLogger('login.email')


def _file_attachment(item):
    import base64
    attachment = {
        "@odata.type": "#microsoft.graph.fileAttachment",
        "name": item["name"],
        "contentType": item.get("content_type") or "application/octet-stream",
        "contentBytes": base64.b64encode(item["content"]).decode("ascii"),
    }
    content_id = str(item.get("content_id") or "").strip()
    if content_id:
        # The HTML names inline parts as ``cid:<content_id>``. Keep the
        # explicit flag supported by RSVP/event mail while defaulting CID
        # attachments, including the brand logo, to inline rendering.
        attachment["contentId"] = content_id
        attachment["isInline"] = bool(item.get("is_inline", True))
    return attachment


def send_mail(*, to, subject, html_body, text_body=None, sender_name=None, save_to_sent=False, attachments=None,
              sender_mailbox=None, reply_to=None, redact_logs=False, configuration=None, cc=None):
    """Send one message. Returns ``(sent, detail)``.

    ``save_to_sent`` keeps a copy in the sender mailbox's Sent Items. Off by
    default so routine notifications do not pile up in the shared mailbox;
    invitations and password resets opt in so staff can see what was sent.

    Trusted server workflows may supply a different ``sender_mailbox`` and
    ``reply_to``. Existing callers retain the configured default mailbox.
    ``redact_logs`` suppresses addresses, content and provider error bodies.
    ``configuration`` is an optional server-owned mail app configuration with
    its own credentials and token cache; omitted for the normal login mail app.

    ``attachments`` is an optional list of ``{"name", "content_type", "content"}``
    (content as bytes), sent as Graph file attachments -- e.g. a calendar invite.
    An item may also carry ``content_id`` and an optional ``is_inline`` flag.
    The brand logo is appended automatically when the HTML references its CID.
    ``cc`` is an optional list of server-selected email addresses.

    ``sent`` is True only when Graph accepted it. When Azure is not configured
    this returns ``(False, "not-configured: …")`` after logging the message —
    the caller records that on the token row and, importantly, still reports
    success to the end user, because whether our mail transport is set up is not
    something an anonymous caller should be able to probe.
    """
    cfg = mail_config() if configuration is None else configuration
    if not (is_configured() if configuration is None else is_configured(configuration)):
        missing = ((", ".join(missing_settings()) or "AZURE_MAIL_ENABLED=false")
                   if configuration is None else 'Dedicated mail application is incomplete or disabled')

        # The body carries a live single-use invitation/reset token. Print it
        # only when DEBUG is on, where the developer needs the link to walk
        # through the flow and the log is their own console. With DEBUG off,
        # log that a send was skipped and nothing more: aggregated production
        # logs are read by more people than should be able to seize an account.
        from django.conf import settings

        if redact_logs:
            logger.warning("Azure mail not configured. Message NOT sent.")
        elif settings.DEBUG:
            logger.warning(
                "Azure mail not configured (%s). Message NOT sent.\n"
                "  To:      %s\n  Subject: %s\n  Body:\n%s",
                missing, to, subject, text_body or html_body,
            )
        else:
            logger.error(
                "Azure mail not configured (%s). Message to %s NOT sent "
                "(subject: %s). See backend/AZURE_SETUP.md.",
                missing, to, subject,
            )
        return False, f"not-configured: {missing}"

    # A template shows the logo by naming its cid; carrying it is this
    # function's job, so no call site has to know the picture exists.
    if html_body and f"cid:{BRAND_LOGO_CID}" in html_body:
        logo = brand_logo_attachment()
        if logo:
            attachments = [*(attachments or []), logo]

    sender = sender_mailbox or cfg['sender']
    try:
        token = _access_token() if configuration is None else _access_token(configuration=configuration)
        response = httpx.post(
            f"{GRAPH_BASE}/users/{sender}/sendMail",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            json={
                "message": {
                    "subject": subject,
                    "body": {"contentType": "HTML", "content": html_body},
                    "toRecipients": [{"emailAddress": {"address": to}}],
                    **({"ccRecipients": [{"emailAddress": {"address": address}} for address in cc]} if cc else {}),
                    **({"replyTo": [{"emailAddress": {"address": reply_to}}]} if reply_to else {}),
                    **({"attachments": [_file_attachment(item) for item in attachments]} if attachments else {}),
                    # Keep the configured mailbox as the authenticated sender,
                    # while showing the staff member who initiated the message
                    # in clients that honour the Graph display name.
                    **({"from": {"emailAddress": {"address": sender, "name": sender_name.strip()}}}
                       if isinstance(sender_name, str) and sender_name.strip() else {}),
                },
                "saveToSentItems": bool(save_to_sent),
            },
            timeout=_HTTP_TIMEOUT,
        )
    except EmailNotConfigured as exc:
        return False, str(exc)
    except (EmailSendError, httpx.HTTPError) as exc:
        if redact_logs:
            logger.error("Azure mail send failed (%s).", type(exc).__name__)
        else:
            logger.error("Azure mail send failed for %s: %s", to, exc)
        return False, str(exc)[:500]

    # 202 Accepted is the documented success for sendMail.
    if response.status_code in (200, 202):
        if redact_logs:
            logger.info("Azure mail accepted for sending.")
        else:
            logger.info("Invitation/reset mail sent to %s", to)
        return True, None

    detail = f"graph {response.status_code}: {response.text[:400]}"
    if redact_logs:
        logger.error("Azure mail send rejected (HTTP %s).", response.status_code)
    else:
        logger.error("Azure mail send failed for %s: %s", to, detail)
    return False, detail
