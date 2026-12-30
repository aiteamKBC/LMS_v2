"""Shared inline-styled HTML pieces of transactional mail: brand, shell, learner palette, invitation copy, buttons, steps and boxes.

Plain inline-styled HTML on purpose: mail clients strip <style> blocks and do
not load external CSS, so a stylesheet would render as unstyled text.

Moved from login/email_azure.py unchanged.
"""
from html import escape


#: The crest, carried by any message whose HTML names it. See
#: ``brand_logo_attachment`` for why it is embedded rather than linked.
BRAND_LOGO_CID = "kbc-brand-logo"
_BRAND = "Kent Business College"


def _shell(heading, intro, button_label, link, footer, extra=""):
    return f"""\
<!doctype html>
<html>
  <body style="margin:0;padding:24px;background:#f4f5f7;font-family:Segoe UI,Arial,sans-serif;color:#1f2933;">
    <table role="presentation" cellpadding="0" cellspacing="0" width="100%" style="max-width:560px;margin:0 auto;background:#ffffff;border-radius:10px;overflow:hidden;border:1px solid #e4e7eb;">
      <tr>
        <td style="background:#0b3d6b;padding:20px 28px;color:#ffffff;font-size:18px;font-weight:600;">{_BRAND}</td>
      </tr>
      <tr>
        <td style="padding:28px;">
          <h1 style="margin:0 0 12px;font-size:20px;color:#0b3d6b;">{heading}</h1>
          <p style="margin:0 0 20px;font-size:15px;line-height:1.55;">{intro}</p>
          <p style="margin:0 0 24px;">
            <a href="{link}" style="display:inline-block;background:#0b3d6b;color:#ffffff;text-decoration:none;padding:12px 22px;border-radius:6px;font-size:15px;font-weight:600;">{button_label}</a>
          </p>
          <p style="margin:0 0 8px;font-size:13px;color:#616e7c;">If the button does not work, copy this link into your browser:</p>
          <p style="margin:0 0 24px;font-size:12px;word-break:break-all;color:#0b3d6b;">{link}</p>
          <p style="margin:0;font-size:13px;color:#616e7c;line-height:1.5;">{footer}</p>{extra}
        </td>
      </tr>
      <tr>
        <td style="padding:16px 28px;background:#f9fafb;font-size:12px;color:#9aa5b1;border-top:1px solid #e4e7eb;">
          This is an automated message from the {_BRAND} learning platform. Please do not reply.
        </td>
      </tr>
    </table>
  </body>
</html>"""


# The invitation uses the learner workspace palette (frontend index.css --kbc-*),
# so the first thing a new learner sees matches the platform they are joining.
_LEARNER_DEEP = "#4B168C"
_LEARNER_PRIMARY = "#5B21B6"
_LEARNER_ACCENT = "#8B5CF6"
_LEARNER_SOFT = "#F3EEFF"
_LEARNER_WASH = "#F7F5FF"
_LEARNER_BORDER = "#E5DDF1"
_LEARNER_TEXT = "#241638"
_LEARNER_MUTED = "#72657F"
# Invitation copy, as approved for the move to the new LMS. Kept as data so the
# HTML and plain-text bodies cannot drift apart.
_INVITE_READY = "Your account is ready on the new Kent Business College learning platform."
_INVITE_START_WITH_BOOKING = (
    "Getting started is simple: set your password, log in, and book a short "
    "introduction with your case owner."
)
# Without a reachable case owner there is no booking step to mention.
_INVITE_START = "Getting started is simple: set your password and log in."
_INVITE_PURPOSE = "The new platform is designed to make your learning easier and reduce unnecessary admin."
_PLATFORM_BENEFITS_TITLE = "Why you’ll love the new LMS"
_PLATFORM_BENEFITS = (
    ("No more double work.",
     "You won’t need to complete your learning on the LMS and then upload the same "
     "progress separately to Aptem. With the new system, you complete your work "
     "once, in one place."),
    ("Everything in one place.",
     "Your learning activities, live sessions and progress are all available "
     "directly inside the new LMS, so it’s much easier to know what you need to do "
     "and where to find it."),
    ("Simple to get started.",
     "We know moving to a new system can feel like a big change, so we’ve made the "
     "process as straightforward as possible. Your case owner will also be there to "
     "help you get comfortable with the platform."),
)
_OPTIONAL_MOVE_TITLE = "Give it a try — there’s no pressure."
_OPTIONAL_MOVE = (
    "Moving to the new LMS is optional. You can continue using your current LMS and "
    "Aptem while you get familiar with the new platform, then switch when you feel ready."
)


def _email_button(label, link, *, primary=True):
    """A table-built button: Outlook ignores padding on a bare <a>."""
    background, colour = (_LEARNER_PRIMARY, "#ffffff") if primary else ("#ffffff", _LEARNER_PRIMARY)
    return f"""<table role="presentation" cellpadding="0" cellspacing="0" style="border-collapse:separate;">
                    <tr>
                      <td bgcolor="{background}" style="background:{background};border:2px solid {_LEARNER_PRIMARY};border-radius:10px;">
                        <a href="{link}" style="display:inline-block;padding:12px 24px;font-size:15px;font-weight:600;color:{colour};text-decoration:none;border-radius:10px;">{label}</a>
                      </td>
                    </tr>
                  </table>"""


def _invitation_step(number, title, body, button):
    """One numbered card; ``number=None`` for a lone step, which needs no numbering."""
    badge = f"""
                  <td width="44" valign="top" style="padding:22px 0 22px 22px;">
                    <div style="width:32px;height:32px;line-height:32px;border-radius:16px;background:{_LEARNER_SOFT};color:{_LEARNER_PRIMARY};font-size:15px;font-weight:700;text-align:center;">{number}</div>
                  </td>""" if number else ""
    return f"""
          <tr>
            <td style="padding:0 32px 16px;">
              <table role="presentation" cellpadding="0" cellspacing="0" width="100%" style="border:1px solid {_LEARNER_BORDER};border-radius:14px;background:#ffffff;">
                <tr>{badge}
                  <td valign="top" style="padding:22px 22px 22px {"14px" if number else "22px"};">
                    <p style="margin:2px 0 6px;font-size:17px;font-weight:700;color:{_LEARNER_TEXT};">{title}</p>
                    {body}
                    {button}
                  </td>
                </tr>
              </table>
            </td>
          </tr>"""


def _initials(name):
    parts = [part for part in str(name).split() if part[:1].isalpha()]
    return "".join(part[0] for part in parts[:2]).upper() or "?"


def _benefits_box():
    items = "".join(
        f'<tr><td valign="top" style="padding:8px 10px 8px 0;font-size:15px;font-weight:700;color:{_LEARNER_ACCENT};">&#10003;</td>'
        f'<td style="padding:8px 0;font-size:14px;line-height:1.55;color:{_LEARNER_TEXT};">'
        f'<strong style="display:block;margin-bottom:2px;color:{_LEARNER_DEEP};">{escape(title)}</strong>{escape(detail)}</td></tr>'
        for title, detail in _PLATFORM_BENEFITS
    )
    return f"""<table role="presentation" cellpadding="0" cellspacing="0" width="100%" style="margin:16px 0 0;">
                      <tr>
                        <td style="padding:14px 16px;background:{_LEARNER_WASH};border-left:3px solid {_LEARNER_ACCENT};border-radius:8px;">
                          <p style="margin:0 0 4px;font-size:13px;font-weight:700;letter-spacing:.5px;text-transform:uppercase;color:{_LEARNER_PRIMARY};">{escape(_PLATFORM_BENEFITS_TITLE)}</p>
                          <table role="presentation" cellpadding="0" cellspacing="0">{items}</table>
                        </td>
                      </tr>
                    </table>"""


def _optional_move_box():
    return f"""<table role="presentation" cellpadding="0" cellspacing="0" width="100%" style="margin:18px 0 0;">
                      <tr>
                        <td style="padding:14px 16px;border:1px solid {_LEARNER_BORDER};border-radius:8px;background:#ffffff;">
                          <p style="margin:0 0 4px;font-size:15px;font-weight:700;color:{_LEARNER_DEEP};">{escape(_OPTIONAL_MOVE_TITLE)}</p>
                          <p style="margin:0;font-size:14px;line-height:1.55;color:{_LEARNER_TEXT};">{escape(_OPTIONAL_MOVE)}</p>
                        </td>
                      </tr>
                    </table>"""
