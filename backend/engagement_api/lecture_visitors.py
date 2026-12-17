"""Visiting presenters for feedback only, based on a final attendance report."""
from dataclasses import dataclass
from hashlib import sha256
import re
from uuid import UUID

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import connection

from curriculum_api.attendance_identity import account_of, teams_identity
from curriculum_api.attendance_link_policy import attendance_bot
from curriculum_api.recording_identities import policy
from curriculum_api.session_results_policy import attendance_name_key
from curriculum_api.tutor_video_policy import name_key


@dataclass(frozen=True)
class Visitor:
    identity_digest: str
    email_digest: str
    name: str


def _digest(group, value):
    return sha256(f'{group}\0{value}'.encode()).hexdigest()


def _external(delivery, addresses, row_ids, label):
    """An unrecognised speaker can still be a learner or a disabled staff member."""
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT EXISTS (SELECT 1 FROM curriculum.live_session_occurrences
                           WHERE id=%s AND status='completed' AND attendance_report_id=%s
                             AND actual_end IS NOT NULL)
               AND NOT EXISTS (SELECT 1 FROM enrolment."Staff_users"
                               WHERE lower(btrim("Email"))=ANY(%s) OR lower(btrim("Username"))=lower(%s))
               AND NOT EXISTS (SELECT 1 FROM login."Login_accounts" WHERE lower(btrim("Email"))=ANY(%s))
               AND NOT EXISTS (SELECT 1 FROM enrolment."Created_users" WHERE lower(btrim("Email"))=ANY(%s))
               AND NOT EXISTS (SELECT 1 FROM "Learner".learners
                               WHERE email_normalized=ANY(%s) OR lower(btrim(secondary_email))=ANY(%s))
               AND NOT EXISTS (SELECT 1 FROM curriculum.live_session_learner_attendance
                               WHERE occurrence_id=%s AND (lower(btrim(learner_email))=ANY(%s)
                                     OR lower(btrim(learner_name))=lower(%s)))
               AND NOT EXISTS (SELECT 1 FROM curriculum.live_session_attendance_aliases
                               WHERE lower(btrim(alias_email))=ANY(%s))
               AND NOT EXISTS (SELECT 1 FROM curriculum.live_session_attendance_identity_links
                               WHERE occurrence_id=%s AND attendance_row_id=ANY(%s))
               AND NOT EXISTS (SELECT 1 FROM curriculum.live_session_attendance_identity_rules
                               WHERE active AND ((identity_kind='email' AND identity_value=ANY(%s))
                                 OR (identity_kind='guest_name' AND module_catalogue_id=%s AND identity_value=%s)
                                 OR (identity_kind='record' AND identity_value=ANY(%s))))
        """, [delivery.occurrence_key, delivery.attendance_reference, addresses, label,
              addresses, addresses, addresses, addresses, delivery.occurrence_key, addresses, label,
              addresses, delivery.occurrence_key, row_ids, addresses, delivery.module_catalogue_id,
              attendance_name_key(label),
              [f'{delivery.occurrence_key}:{row}' for row in row_ids]])
        return cursor.fetchone()[0]


def _visitor(delivery, person, records, rules):
    try:
        tenant, subject = UUID(person['tenant']), UUID(person['id'])
        validate_email(person['email'])
    except (ValueError, ValidationError):
        return None
    label = ' '.join(person['name'].split())
    if (not tenant.int or not subject.int or not name_key(label) or len(label) > 255
            or any(ch in person['name'] for ch in '\r\n')
            or not all(ch.isalpha() or ch in " .-'’" for ch in label)
            or attendance_bot({'display_name': label, 'email': person['email']})):
        return None
    addresses = {person['email']}
    row_ids = []
    for record in records:
        raw = {'raw_data': record}
        kind, obj, org, name = teams_identity(raw)
        email = str(record.get('emailAddress') or '').strip().casefold()
        if obj.casefold() != person['id']:
            if email == person['email'] or name_key(name) == name_key(label):
                return None
            continue
        identity = record.get('identity') or {}
        if (kind != 'user' or org.casefold() != person['tenant'] or email != person['email']
                or str(record.get('role') or '').lower() != 'presenter'
                or name != person['name'] or record.get('identityAmbiguous')
                or any(identity.get(k) for k in ('application', 'applicationInstance', 'guest', 'phone'))
                or re.search('application|guest|phone|encrypted', str(identity.get('@odata.type', '')), re.I)
                or record.get('attendanceReportId') != delivery.attendance_reference
                or not record.get('rowId')):
            return None
        row_ids.append(record['rowId'])
        addresses.update(str(a).strip().casefold() for a in account_of(raw)['otherEmails'])
    if not row_ids:
        return None
    for alias in rules.get('microsoft_identities', []):
        if (UUID(alias['user_id']) == subject and UUID(alias['tenant_id']) == tenant
                or addresses.intersection(str(a).strip().casefold() for a in
                                          [alias['email'], *alias.get('attendance_emails', [])])):
            return None
    if not _external(delivery, list(addresses), row_ids, label):
        return None
    return Visitor(_digest(delivery.group_id, f'{tenant}:{subject}'),
                   _digest(delivery.group_id, person['email']), label)


def installed():
    with connection.cursor() as cursor:
        cursor.execute("""SELECT to_regclass('"Feedback".lecture_visitors') IS NOT NULL""")
        return cursor.fetchone()[0]


def candidates(delivery, people, records):
    presenters = [p for p in people if p['role'] == 'presenter' and not p['trusted_staff']
                  and not p['service_account'] and p['intervals']]
    if not presenters or not delivery.group_id.strip() or not delivery.attendance_reference.strip():
        return {}
    if not installed():
        return {}  # Existing staff-only installations before migration 0026.
    rules = policy()
    return {p['id']: visitor for p in presenters if (visitor := _visitor(delivery, p, records, rules))}


def feedback_name(delivery, visitor, *, remember=False):
    """Preview a name or claim it in the decision transaction. Never rebind an account."""
    with connection.cursor() as cursor:
        if remember:
            cursor.execute("""INSERT INTO "Feedback".lecture_visitors
                (group_id,identity_digest,email_digest,source_delivery_id)
                VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING source_delivery_id""",
                [delivery.group_id, visitor.identity_digest, visitor.email_digest, delivery.pk])
            if cursor.fetchone():
                return visitor.name
        cursor.execute("""SELECT t.resolved_name, v.enabled AND v.identity_digest=%s AND v.email_digest=%s
              AND d.group_id=v.group_id AND d.status<>'cancelled' AND d.attendance_source=%s
              AND t.state IN ('verified','confirmed') AND t.reason='visiting_lecturer'
              AND t.resolved_name=d.tutor_name AS valid
            FROM "Feedback".lecture_visitors v
            JOIN "Feedback".lecture_attribution t ON t.delivery_id=v.source_delivery_id
            JOIN "Feedback".feedback_deliveries d ON d.id=t.delivery_id
            WHERE v.group_id=%s AND (v.identity_digest=%s OR v.email_digest=%s)"""
            + (' FOR SHARE OF v' if remember else ''),
            [visitor.identity_digest, visitor.email_digest, delivery.attendance_source,
             delivery.group_id, visitor.identity_digest, visitor.email_digest])
        matches = cursor.fetchall()
        if not matches and not remember:
            return visitor.name
        return matches[0][0] if len(matches) == 1 and matches[0][1] else None
