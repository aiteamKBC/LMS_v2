"""Credit a completed Native MCM once in the canonical learner hours ledger."""
import json
from datetime import datetime, timezone as utc_timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import connection, transaction, OperationalError

from coach_api.reviews.infrastructure.migrated_otjh import query, require_mcm_credit_month, table


UK = ZoneInfo('Europe/London')
BASIS = 'native-review:configured-hours'


def completed_instant(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime):
        raise ValueError('The MCM completion time is unavailable; no hours were recorded.')
    return value if value.tzinfo else value.replace(tzinfo=utc_timezone.utc)


def record_completion(instance):
    """The caller holds the Native instance transaction and transition lock."""
    from curriculum_api.review_management.infrastructure import type_rows as review_types, template_rows as reviews
    from curriculum_api.review_management.domain.classification import REVIEW_TYPE_CODE_MCM
    from curriculum_api.review_management.domain.otjh_rules import template_otjh_hours

    template = reviews.get_review_template_row(instance['review_template_id'], include_deleted=True)
    if not template:
        return
    review_type = review_types.get_review_type(template.get('review_type_id'))
    if not review_type or review_type.get('code') != REVIEW_TYPE_CODE_MCM:
        return
    hours = template_otjh_hours(template)
    if hours <= 0:
        return
    if instance.get('status') != 'completed' or not connection.in_atomic_block:
        raise ValueError('MCM hours require an atomic completed review.')

    reference = f"native-review:{instance['id']}"
    lock = ' FOR UPDATE' if connection.vendor == 'postgresql' else ''
    owners = query(f'SELECT id,enrolment_id,aptem_id FROM {table("learners")} WHERE id=%s{lock}',
                   [instance['learner_id']])
    if len(owners) != 1 or not owners[0].get('enrolment_id'):
        raise ValueError('The MCM learner association is unavailable; no hours were recorded.')
    owner = owners[0]
    # A repeated completion or retry must keep the original hours and month.
    if query(f'''SELECT id FROM {table("learner_progress_entries")}
        WHERE learner_id=%s AND canonical_activity_key=%s''', [owner['id'], reference]):
        return
    if connection.vendor == 'postgresql':
        try:
            with transaction.atomic():
                accounts = query('SELECT id FROM enrolment."Created_users" WHERE id=%s FOR UPDATE NOWAIT',
                                 [owner['enrolment_id']])
                if not accounts:
                    raise ValueError('The MCM learner account is unavailable.')
        except OperationalError as exc:
            if getattr(exc.__cause__, 'sqlstate', None) == '55P03':
                raise ValueError("The learner's hours are being updated. Please retry MCM completion.") from exc
            raise

    at = completed_instant(instance.get('completed_at'))
    month = at.astimezone(UK).strftime('%Y-%m')
    require_mcm_credit_month(owner, month)
    seconds = Decimal(str(hours)) * 3600
    payload = {'original_source_ref': reference, 'reviewOtjh': {
        'instanceId': instance['id'], 'templateId': instance['review_template_id'],
        'hours': hours, 'basis': BASIS, 'completedAt': at.isoformat()}}
    query(f'''INSERT INTO {table("learner_progress_entries")}
        (learner_id,enrolment_id,entry_order,kind,module_title,week_title,component_ref,component_title,
         component_type,expected_otjh,actual_seconds,actual_basis,reporting_started_at,
         reporting_ended_at,reporting_month,reporting_timestamp_label,source_system,
         canonical_activity_key,component_link_source,component_link_status,accepted,
         activity_status,submitted_at,source_payload)
        SELECT %s,%s,coalesce(max(entry_order),0)+1,'native_review','','',%s,%s,'review',%s,%s,%s,
            %s,%s,%s,'Review completion','lms_review',%s,'native_review','non_component_activity',true,
            'Completed',%s,%s FROM {table("learner_progress_entries")} WHERE learner_id=%s RETURNING id''',
        [owner['id'], owner['enrolment_id'], reference, template.get('name') or 'Monthly Coaching Meeting',
         hours, seconds, BASIS, at, at, month, reference, at, json.dumps(payload), owner['id']])
    query(f'''UPDATE {table("learners")} SET completed_hours=completed_hours+%s WHERE id=%s''',
          [hours, owner['id']])
