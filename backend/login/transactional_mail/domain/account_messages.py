"""Account mail bodies: invitation, LMS introduction request, password reset and access request.

Moved from login/email_azure.py unchanged.
"""
from html import escape

from login.transactional_mail.domain.message_layout import (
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
from login.transactional_mail.domain.tutor_messages import _detail_table


def invitation_message(*, display_name, link, expires_days, booking_owner=None, booking_link=None):
    """The account invitation. ``booking_owner``/``booking_link`` add the
    one-to-one LMS introduction as a second step; both are needed, so a
    half-known case owner simply leaves it out.

    The booking link is separate from the password link and reusable (see
    ``login.lms_introduction``), so the once-only expiry note sits with step 1.
    """
    greeting = f"Hello {display_name}," if display_name else "Hello,"
    subject = f"Your {_BRAND} account — set your password"
    booking = bool(booking_owner and booking_link)
    start = _INVITE_START_WITH_BOOKING if booking else _INVITE_START
    paragraph = f'<p style="margin:0 0 10px;font-size:15px;line-height:1.6;color:{_LEARNER_TEXT};">'
    safe_link = escape(link, quote=True)
    steps = _invitation_step(
        1 if booking else None, "Set your password",
        f'<p style="margin:0 0 16px;font-size:14px;line-height:1.6;color:{_LEARNER_MUTED};">Activate your account '
        f"and sign in. This link works once and expires in {expires_days} days.</p>",
        _email_button("Set your password", safe_link),
    )
    fallback_links = (
        f'<p style="margin:0 0 4px;font-size:12px;color:{_LEARNER_MUTED};">Set your password:</p>'
        f'<p style="margin:0 0 12px;font-size:12px;word-break:break-all;"><a href="{safe_link}" style="color:{_LEARNER_PRIMARY};">{safe_link}</a></p>'
    )
    if booking:
        owner, safe_booking = escape(booking_owner), escape(booking_link, quote=True)
        steps += _invitation_step(
            2, "Book your LMS introduction",
            f"""<table role="presentation" cellpadding="0" cellspacing="0" style="margin:4px 0 14px;">
                      <tr>
                        <td valign="middle" style="width:40px;height:40px;border-radius:20px;background:{_LEARNER_PRIMARY};color:#ffffff;font-size:14px;font-weight:700;text-align:center;">{escape(_initials(booking_owner))}</td>
                        <td valign="middle" style="padding-left:12px;">
                          <p style="margin:0;font-size:14px;font-weight:700;color:{_LEARNER_TEXT};">{owner}</p>
                          <p style="margin:2px 0 0;font-size:12px;color:{_LEARNER_MUTED};">Your case owner</p>
                        </td>
                      </tr>
                    </table>
                    <p style="margin:0 0 16px;font-size:14px;line-height:1.6;color:{_LEARNER_MUTED};">A short one-to-one on Microsoft Teams where {owner} shows you around the platform. Pick a time that suits you and you will get a Teams invitation by email.</p>""",
            _email_button("Book my LMS introduction", safe_booking, primary=False),
        )
        fallback_links += (
            f'<p style="margin:0 0 4px;font-size:12px;color:{_LEARNER_MUTED};">Book your one-to-one LMS introduction:</p>'
            f'<p style="margin:0;font-size:12px;word-break:break-all;"><a href="{safe_booking}" style="color:{_LEARNER_PRIMARY};">{safe_booking}</a></p>'
        )
    preheader = (
        "Set your password and book your one-to-one LMS introduction." if booking
        else "Set your password to activate your learning account."
    )
    html = f"""\
<!doctype html>
<html>
  <body style="margin:0;padding:0;background:{_LEARNER_WASH};font-family:Segoe UI,Arial,sans-serif;color:{_LEARNER_TEXT};">
    <div style="display:none;max-height:0;overflow:hidden;opacity:0;color:{_LEARNER_WASH};">{preheader}</div>
    <table role="presentation" cellpadding="0" cellspacing="0" width="100%" style="background:{_LEARNER_WASH};">
      <tr>
        <td align="center" style="padding:28px 12px;">
          <table role="presentation" cellpadding="0" cellspacing="0" width="100%" style="max-width:600px;background:#ffffff;border-radius:18px;overflow:hidden;border:1px solid {_LEARNER_BORDER};">
            <tr>
              <td bgcolor="{_LEARNER_DEEP}" style="background:{_LEARNER_DEEP};background-image:linear-gradient(108deg,{_LEARNER_DEEP} 0%,{_LEARNER_PRIMARY} 60%,{_LEARNER_ACCENT} 100%);padding:30px 32px;">
                <p style="margin:0 0 18px;font-size:13px;font-weight:700;letter-spacing:1px;text-transform:uppercase;color:#E2C8FF;">{_BRAND}</p>
                <h1 style="margin:0;font-size:26px;line-height:1.25;color:#ffffff;">Welcome to the new LMS</h1>
              </td>
            </tr>
            <tr>
              <td style="padding:28px 32px 20px;">
                {paragraph}{escape(greeting)}</p>
                {paragraph}{escape(_INVITE_READY)}</p>
                {paragraph}{escape(start)}</p>
                {paragraph}{escape(_INVITE_PURPOSE)}</p>
                {_optional_move_box()}
                {_benefits_box()}
              </td>
            </tr>{steps}
            <tr>
              <td style="padding:8px 32px 28px;">
                <table role="presentation" cellpadding="0" cellspacing="0" width="100%" style="border-top:1px solid {_LEARNER_BORDER};">
                  <tr>
                    <td style="padding-top:18px;">
                      <p style="margin:0 0 10px;font-size:13px;font-weight:700;color:{_LEARNER_MUTED};">Button not working? Copy a link into your browser.</p>
                      {fallback_links}
                      <p style="margin:16px 0 0;font-size:12px;line-height:1.6;color:{_LEARNER_MUTED};">If you were not expecting this email, you can ignore it — no account is active until a password is set.</p>
                    </td>
                  </tr>
                </table>
              </td>
            </tr>
            <tr>
              <td style="padding:16px 32px;background:{_LEARNER_SOFT};font-size:12px;color:{_LEARNER_MUTED};">
                This is an automated message from the {_BRAND} learning platform. Please do not reply.
              </td>
            </tr>
          </table>
        </td>
      </tr>
    </table>
  </body>
</html>"""
    text = (
        f"{greeting}\n{_INVITE_READY}\n{start}\n{_INVITE_PURPOSE}\n"
        f"{_OPTIONAL_MOVE_TITLE}\n{_OPTIONAL_MOVE}\n"
        f"{_PLATFORM_BENEFITS_TITLE.upper()}\n"
        + "".join(f"✓ {title}\n{detail}\n" for title, detail in _PLATFORM_BENEFITS)
        + f"\n{'Step 1 - ' if booking else ''}Set your password:\n{link}\n"
        f"This link can be used once and expires in {expires_days} days.\n"
    )
    if booking:
        text += (
            f"\nStep 2 - Book a one-to-one LMS introduction with your case owner, {booking_owner}:\n"
            f"{booking_link}\n"
        )
    return subject, html, text


def lms_introduction_request_message(*, owner_name, learner_name, learner_email,
                                     when_label, note, timetable_link, updated=False,
                                     invite_sent=True):
    """Tell a case owner a learner booked their one-to-one LMS introduction.

    The booking already sits on the case owner's timetable and, when
    ``invite_sent``, in their Teams calendar. No token, nothing secret: the
    button only opens the timetable, where the meeting can be moved or resent.
    """
    learner = learner_name or learner_email
    subject = f"LMS introduction booked — {learner}"
    verb = "moved" if updated else "booked"
    where = (
        "It is in your Teams calendar, and they have been sent the Teams invitation."
        if invite_sent else
        "Microsoft did not accept the Teams invitation, so it is not in your Teams "
        "calendar yet. Open it on your timetable to send it again."
    )
    html = _shell(
        heading="LMS introduction booked",
        intro=(
            f"<strong>{escape(learner)}</strong> has {verb} a one-to-one LMS "
            f"introduction with you. {where}"
            f'<br><br>{_detail_table([("Learner", learner_name), ("Email", learner_email), ("Time", when_label), ("Note", note)])}'
        ),
        button_label="Open my timetable",
        link=escape(timetable_link, quote=True),
        footer="You can reschedule or cancel it from your timetable like any other booking.",
    )
    text = (
        f"{learner} has {verb} a one-to-one LMS introduction with you. {where}\n\n"
        f"Learner: {learner_name}\nEmail: {learner_email}\nTime: {when_label}\n"
        + (f"Note: {note}\n" if note else "")
        + f"\nOpen your timetable:\n{timetable_link}\n"
    )
    return subject, html, text


def reset_message(*, display_name, link, expires_hours):
    greeting = f"Hello {display_name}," if display_name else "Hello,"
    subject = f"Reset your {_BRAND} password"
    html = _shell(
        heading="Reset your password",
        intro=(
            f"{greeting}<br><br>We received a request to reset the password for "
            "this account. Use the button below to choose a new one."
        ),
        button_label="Reset password",
        link=link,
        footer=(
            f"This link can be used once and expires in {expires_hours} hour(s). "
            "If you did not request a reset, you can ignore this email — your "
            "current password remains unchanged."
        ),
    )
    text = (
        f"{greeting}\n\nWe received a request to reset your password.\n\n"
        f"Reset it here:\n{link}\n\n"
        f"This link can be used once and expires in {expires_hours} hour(s).\n"
        "If you did not request this, ignore this email.\n"
    )
    return subject, html, text


def access_request_message(*, requester_name, requester_email, console_url):
    """Mail an administrator that somebody is waiting for an access grant.

    Sent by the person themselves from the /access-required page, so the body
    carries only what the administrator needs to act: who is asking, and a link
    to the Accounts screen where the grant is made. No token, nothing secret —
    unlike the invitation and reset mails, this one is safe in a shared inbox.
    """
    who = requester_name or requester_email
    subject = f"Access request — {who}"
    html = _shell(
        heading="Someone is waiting for access",
        intro=(
            f"<strong>{who}</strong> ({requester_email}) has signed in to the "
            f"{_BRAND} platform but has no access level yet, so there is nothing "
            "they can open. Grant them one from the Accounts screen."
        ),
        button_label="Open Accounts",
        link=console_url,
        footer=(
            "Click their name on that screen to choose an access level. They will "
            "be able to use the platform on their next request — they do not need "
            "to sign in again."
        ),
    )
    text = (
        f"{who} ({requester_email}) has signed in but has no access level yet.\n\n"
        f"Grant one here:\n{console_url}\n"
    )
    return subject, html, text
