"""Durable monthly coach report delivery; no email is sent from page requests."""
import logging

from django.utils import timezone
from learner_api.models import StaffUser
from login import email_azure

from coach_api.quality.infrastructure import quality_review_store as store
from coach_api.monthly_activity.application.monthly_effectiveness_report import LONDON, build_report, load_reviews, report_window
from coach_api.monthly_activity.infrastructure.monthly_effectiveness_render import chart_png, email_body, report_pdf
from coach_api.recordings.infrastructure.coach_directory import coaches as _coaches


log = logging.getLogger("coach_api.monthly_effectiveness_delivery")
CC_NAMES = ('Tina Wright', 'Mohamed Elmasry', 'Ella')
CHART_CID = 'coach-effectiveness-trend'


def due(now):
    local = now.astimezone(LONDON)
    return local.day == 25 and local.hour >= 9


def cc_addresses():
    """Resolve the three named staff from the directory, refusing ambiguity."""
    rows = list(StaffUser.objects.filter(username__in=CC_NAMES).only('username', 'email'))
    addresses = []
    for name in CC_NAMES:
        matches = [row for row in rows if (row.username or '').strip() == name and row.email]
        if len(matches) != 1 or '@' not in matches[0].email:
            raise ValueError('A monthly report CC recipient is missing or ambiguous in the staff directory.')
        addresses.append(matches[0].email.strip())
    if len({email.casefold() for email in addresses}) != len(addresses):
        raise ValueError('Monthly report CC recipients must have distinct email addresses.')
    return addresses


def claim(month, coach_email, cutoff):
    """A committed unique claim before Graph prevents duplicate monthly sends."""
    with store.connect(write=True) as connection:
        row = connection.execute('''INSERT INTO lms_quality.monthly_effectiveness_email
            (month, coach_email, as_of) VALUES (%s, %s, %s)
            ON CONFLICT (month, coach_email) DO NOTHING RETURNING coach_email''',
            [month, coach_email, cutoff]).fetchone()
        return bool(row)


def claimed_coaches(month):
    with store.connect() as connection:
        row = connection.execute("SELECT to_regclass('lms_quality.monthly_effectiveness_email') IS NOT NULL AS ready").fetchone()
        if not row or not row['ready']:
            raise RuntimeError('monthly_coach_report_schema_not_installed')
        rows = connection.execute('SELECT coach_email FROM lms_quality.monthly_effectiveness_email WHERE month=%s',
                                  [month]).fetchall()
        return {row['coach_email'] for row in rows}


def finish(month, coach_email, accepted, now):
    with store.connect(write=True) as connection:
        connection.execute('''UPDATE lms_quality.monthly_effectiveness_email
            SET state=%s, sent_at=%s WHERE month=%s AND coach_email=%s AND state='sending' ''',
            ['accepted' if accepted else 'uncertain', now if accepted else None, month, coach_email])


def dispatch(now=None, *, sender=None, reviews=None, coaches=None, cc=None):
    """Send once per active coach on the 25th after 09:00 UK time.

    Provider failures remain uncertain and require operator review, because a
    timeout can occur after Microsoft accepted the message.
    """
    now = now or timezone.now()
    result = {'accepted': 0, 'uncertain': 0, 'failed': 0, 'alreadyClaimed': 0, 'coaches': 0}
    if not due(now):
        return result
    start, cutoff = report_window(now)
    owners = _coaches(active_only=True) if coaches is None else coaches
    result['coaches'] = len(owners)
    existing = claimed_coaches(start.date())
    pending = [coach for coach in owners if coach['email'].strip().casefold() not in existing]
    result['alreadyClaimed'] = len(owners) - len(pending)
    if not pending:
        return result
    if sender is None and not email_azure.is_configured():
        raise RuntimeError('monthly_coach_report_mail_not_configured')
    recipients = cc_addresses() if cc is None else cc
    records = load_reviews() if reviews is None else reviews
    for coach in pending:
        address = coach['email'].strip().casefold()
        claimed = False
        try:
            report = build_report(records, address, coach['name'], now)
            chart = chart_png(report)
            pdf = report_pdf(report, chart)
            text, html = email_body(report)
            claimed = claim(start.date(), address, cutoff)
            if not claimed:
                result['alreadyClaimed'] += 1
                continue
            attachments = [
                {'name': f"coach-effectiveness-{start:%Y-%m}.pdf", 'content_type': 'application/pdf', 'content': pdf},
                {'name': 'coach-effectiveness-trend.png', 'content_type': 'image/png',
                 'content': chart, 'content_id': CHART_CID, 'is_inline': True},
            ]
            try:
                accepted, _ = (sender or email_azure.send_mail)(
                    to=address, cc=[recipient for recipient in recipients if recipient.casefold() != address],
                    subject=f"Coach Effectiveness | {start:%B %Y}", text_body=text, html_body=html,
                    attachments=attachments, sender_name='Kent Business College',
                    save_to_sent=True, redact_logs=True)
            except Exception as error:  # Provider result might be unknown.
                log.error('monthly_effectiveness_email_provider_error type=%s', type(error).__name__)
                accepted = False
            finish(start.date(), address, accepted, now)
            result['accepted' if accepted else 'uncertain'] += 1
        except Exception as error:
            # A failed coach never prevents the next coach's report. A claim made
            # before the failure remains non-retryable until manually reviewed.
            result['uncertain' if claimed else 'failed'] += 1
            log.error('monthly_effectiveness_email_failed type=%s', type(error).__name__)
    return result
