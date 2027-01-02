"""Read-only presentation of the exact installed late-approval repair.

The signed rows remain immutable. Current rows and original captures are
separate reports; neither a cache nor an export may pass one off as the other.
"""
import json

from . import verified_milena_late_approval as verified


def active(owner, query):
    if not owner or owner.get('id') != verified.OWNER or not verified.RECEIPT_PATH.exists():
        return False
    from django.conf import settings
    if any(settings.DATABASES.get(alias, {}).get('HOST') not in verified.ALLOWED_HOSTS
           or settings.DATABASES.get(alias, {}).get('NAME') != 'neondb'
           for alias in ('default', 'enrolment')):
        return False
    rows = query('''SELECT id,learner_id,kind,source_system,source_activity_id,
        source_attempt_key,canonical_activity_key,actual_seconds,accepted,deleted_at,
        reporting_month,submitted_at,declared_completed_at
        FROM "Learner".learner_progress_entries
        WHERE learner_id=%s AND canonical_activity_key=%s AND deleted_at IS NULL''',
        [verified.OWNER, 'extra_activities:' + verified.ACTIVITY])
    if not rows:
        return False  # A rehearsal receipt cannot activate before its transaction commits.
    verified.require(len(rows) == 1, 'Late approval has ambiguous Progress lineage')
    return verified.preserves_late_approval_month(rows[0])


def separate_captures(learner, report, *, query, month_state):
    owner = learner.get('_canonical_profile') or learner.get('_profile')
    if report['month'] not in verified.MONTHS or not active(owner, query):
        return report
    captures = query('''SELECT id,report_month,signer_role,signer_name,signed_at,
        review_confirmed,snapshot_digest,signature_data::text AS signature_data
        FROM "Learner".learner_monthly_signatures
        WHERE learner_id=%s AND report_month IN (%s,%s) ORDER BY report_month,id''',
        [verified.OWNER, *verified.MONTHS])
    verified.verify_signed_captures(captures)
    snapshots = []
    for capture in captures:
        if capture['report_month'] != report['month']:
            continue
        body = json.loads(capture['signature_data'])
        signs = [{**capture, 'url': body['url']}]
        state = month_state(report['month'], body['rows'], signs,
                            lock={'month_status': 'partially_signed', 'locked_at': None})
        snapshots.append({**state, 'rows': body['rows'],
            'snapshot_digest': capture['snapshot_digest'],
            'report_revision': 'original_signed_capture', 'signature_id': capture['id']})
    verified.require(bool(snapshots), 'Original signed report capture unavailable')
    return {**report, 'report_revision': 'current_after_approval',
        'signed_snapshots': snapshots,
        'post_signature_approval_seconds': verified.SECONDS if report['month'] == verified.MONTH else 0}
