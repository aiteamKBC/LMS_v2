"""Transactional email via Microsoft Graph (Azure AD application permissions).

Used for the two mails this feature sends: the platform invitation and the
password reset. Both are security-sensitive, so the transport is explicit about
failure — a mail that did not send is recorded on the token row
(``Send_error``) rather than being swallowed.

Why Graph and not SMTP
----------------------
The tenant is already Microsoft 365 and the project already talks to Graph
(``learner_api/calendar_connections.py``). Graph with an app-only token needs no
mailbox password and can be scoped to a single sender via an application access
policy, which SMTP AUTH cannot.

Configuration
-------------
Set in ``backend/.env``. See ``AZURE_SETUP.md`` for how to obtain them.

    AZURE_MAIL_TENANT_ID       # directory (tenant) id of the app registration
    AZURE_MAIL_CLIENT_ID       # application (client) id
    AZURE_MAIL_CLIENT_SECRET   # client secret VALUE (not the secret id)
    AZURE_MAIL_SENDER          # the mailbox to send as, e.g. noreply@…
    AZURE_MAIL_ENABLED         # "false" to force console fallback

This deployment registered its mail app under different names, so each setting
also accepts the ``AZURE_LOGIN_APP_*`` / ``AZURE_EMAIL`` spelling actually
present in ``.env`` (app ``LMS_Email_login_and_Invitations``):

    AZURE_LOGIN_APP_TENANT_ID      -> AZURE_MAIL_TENANT_ID
    AZURE_LOGIN_APP_CLIENT_ID      -> AZURE_MAIL_CLIENT_ID
    AZURE_LOGIN_APP_CLIENT_SECRET  -> AZURE_MAIL_CLIENT_SECRET
    AZURE_EMAIL                    -> AZURE_MAIL_SENDER

The app registration needs the **application** permission ``Mail.Send``
(not delegated), with admin consent granted. Confirm with a client-credentials
token: its ``roles`` claim must contain ``Mail.Send``. An app registered only for
interactive sign-in (one with a redirect URI) will not have it by default, and
the failure surfaces as a Graph 403 at send time rather than at startup.

There is deliberately **no** fallback to the tenant-wide ``MICROSOFT_*``
credentials. Those belong to the calendar app, which has no ``Mail.Send``; with a
sender configured, falling back to them would flip ``is_configured()`` to True
and turn an honest "not configured" into an opaque 403 on every send.

Falls back to logging when it is not configured, so the whole invitation and
reset flow is exercisable end-to-end before Azure exists. The full link — which
contains a live single-use token — is printed only when ``DEBUG`` is on; with
DEBUG off the fallback logs that a send was skipped and no token. Either way
``send_mail`` reports ``configured=False`` so callers can tell the difference
between "sent" and "printed to a console".


This module is now a compatibility facade. The transport and the message
bodies live in ``login/transactional_mail/{domain,infrastructure}/`` and are
re-exported here, so every caller and test keeps using ``login.email_azure``.
``forward_attribute_writes`` passes a patch on this module (``send_mail``,
``is_configured``, ``mail_config``, ``httpx``, ``_token_cache``...) on to the
moved code. The settings, token cache and send behaviour moved unchanged.
"""
from __future__ import annotations

import logging  # noqa: F401 - email_azure stays the patch point
import hashlib  # noqa: F401 - email_azure stays the patch point
import os  # noqa: F401 - email_azure stays the patch point
import threading  # noqa: F401 - email_azure stays the patch point
import time  # noqa: F401 - email_azure stays the patch point
from functools import lru_cache  # noqa: F401 - email_azure stays the patch point
from html import escape  # noqa: F401 - email_azure stays the patch point
from pathlib import Path  # noqa: F401 - email_azure stays the patch point

import httpx  # noqa: F401 - email_azure stays the patch point
from login.transactional_mail.domain.mail_errors import (  # noqa: F401 - email_azure stays the patch point
    EmailNotConfigured,
    EmailSendError,
)
from login.transactional_mail.domain.message_layout import (  # noqa: F401 - email_azure stays the patch point
    BRAND_LOGO_CID,
    _BRAND,
    _INVITE_PURPOSE,
    _INVITE_READY,
    _INVITE_START,
    _INVITE_START_WITH_BOOKING,
    _LEARNER_ACCENT,
    _LEARNER_BORDER,
    _LEARNER_DEEP,
    _LEARNER_MUTED,
    _LEARNER_PRIMARY,
    _LEARNER_SOFT,
    _LEARNER_TEXT,
    _LEARNER_WASH,
    _OPTIONAL_MOVE,
    _OPTIONAL_MOVE_TITLE,
    _PLATFORM_BENEFITS,
    _PLATFORM_BENEFITS_TITLE,
    _benefits_box,
    _email_button,
    _initials,
    _invitation_step,
    _optional_move_box,
    _shell,
)
from login.transactional_mail.domain.account_messages import (  # noqa: F401 - email_azure stays the patch point
    access_request_message,
    invitation_message,
    lms_introduction_request_message,
    reset_message,
)
from login.transactional_mail.domain.tutor_messages import (  # noqa: F401 - email_azure stays the patch point
    _detail_table,
    _module_card,
    _module_text,
    tutor_assignment_message,
)
from login.transactional_mail.infrastructure.mail_settings import (  # noqa: F401 - email_azure stays the patch point
    _SETTING_SOURCES,
    _first_set,
    _setting,
    is_configured,
    mail_config,
    missing_settings,
)
from login.transactional_mail.infrastructure.graph_token import (  # noqa: F401 - email_azure stays the patch point
    GRAPH_BASE,
    _HTTP_TIMEOUT,
    _SCOPE,
    _TOKEN_ENDPOINT,
    _TOKEN_SKEW,
    _access_token,
    _application_token_caches,
    _token_cache,
    _token_lock,
)
from login.transactional_mail.infrastructure.brand_logo import (  # noqa: F401 - email_azure stays the patch point
    _BRAND_LOGO_PATH,
    _brand_logo_bytes,
    brand_logo_attachment,
)
from login.transactional_mail.infrastructure.graph_send import (  # noqa: F401 - email_azure stays the patch point
    _file_attachment,
    send_mail,
)

logger = logging.getLogger("login.email")


from .transactional_mail.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("transactional_mail",))
