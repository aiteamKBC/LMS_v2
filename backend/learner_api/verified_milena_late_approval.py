"""Private Dev-only late-approval guard. Never callable through a public endpoint.

This is an exact, one-activity append, not permission to edit a signed month.
The offline repair driver must lock both months BEFORE updating the pending
row, verify the original source approval evidence, and enforce all post-write
invariants in the same transaction. Ordinary approval guards remain intact.
"""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path

OWNER = 558
ENROLMENT = 408
OWNER_UUID = 'fda4edf3-7e16-440f-a70c-5e49ef6ed627'
ACTIVITY = 'e3db79da-c40b-4d2c-85c7-e89577ae01ee'
REFLECTION = 'ab862756-a33e-452d-a7ec-0576fd35c7ae'
TITLE = 'Project Controls, Funding Management and Stakeholder Reporting'
DOC_MD5 = '9a18dfb5a858fe15eda7bff9b097f9e2'
PENDING_MD5 = '44373e2098e64bb8b96b8f8e16e33469'
SUBMITTED = '2026-11-11T15:45:07.989451+00:00'
MONTH = '2026-10'
MONTHS = ('2026-10', '2026-11')
SECONDS = 32400
CODES = ['K3', 'K5', 'S3', 'S6', 'S8', 'B1', 'B3']
SIGNATURES = {
    '2026-10': (9060, 'c72cdef605c7e0fabfe36bcc2928568bf9274b2df8d1894ac640cc06f13ff855',
                '470ca9e03245d79b02eb480a5e9e58eb', 61),
    '2026-11': (9061, 'fa7b9d41e70d674f0e835c01c810044d6efd2744b951ff0f0a7e0263dc70b19a',
                'e72913ca606b7c16f9c7360120eda966', 87),
}
ALLOWED_HOSTS = {
    'ep-odd-grass-ab4t9q2o.eu-west-2.aws.neon.tech',
    'ep-odd-grass-ab4t9q2o-pooler.eu-west-2.aws.neon.tech',
}
RECEIPT_PATH = Path(__file__).resolve().parents[1] / '.runtime' / 'verified-milena-late-allocation.private.json'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def instant(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(isinstance(value, datetime) and value.tzinfo is not None, 'Missing timezone-aware timestamp')
    return value.astimezone(timezone.utc).isoformat()


def require_dev_hosts(databases):
    require(all(databases.get(alias, {}).get('HOST') in ALLOWED_HOSTS
                and databases.get(alias, {}).get('NAME') == 'neondb'
                for alias in ('default', 'enrolment')), 'Dev-only database aliases required')


def validate_claim(activity, owner, seconds, month, receipt):
    """Validate exact identity and original approval provenance, never invent metadata."""
    require(int(owner['id']) == OWNER and int(owner['enrolment_id']) == ENROLMENT
            and owner['learner_type'] == 'commercial',
            'Wrong learner identity')
    require(str(activity['id']) == ACTIVITY and int(activity['learner_id']) == OWNER
            and activity['learner_kind'] == 'commercial' and activity['title'] == TITLE
            and str(activity['source_reflection_id']) == REFLECTION
            and activity['status'] == 'approved' and activity.get('progress_entry_id') is None
            and Decimal(str(activity['requested_minutes'])) == Decimal(540)
            and Decimal(str(activity['approved_minutes'])) == Decimal(540)
            and int(activity['version']) == 1
            and instant(activity['submitted_at']) == SUBMITTED
            and str(activity['activity_date']) == '2026-11-11'
            and seconds == SECONDS and month == MONTH, 'Unexpected approval identity or duration')
    require(receipt.get('pending_row_md5') == PENDING_MD5
            and receipt.get('full_submission_md5') == DOC_MD5
            and receipt.get('activity_id') == ACTIVITY and receipt.get('source_reflection_id') == REFLECTION,
            'Original pending evidence required')
    evidence_hash = receipt.get('source_evidence_sha256')
    require(isinstance(evidence_hash, str) and len(evidence_hash) == 64
            and all(ch in '0123456789abcdef' for ch in evidence_hash)
            and set(evidence_hash) != {'0'}, 'Original exported approval evidence hash required')
    source = receipt.get('source_approval')
    require(isinstance(source, dict) and set(source) == {'reviewed_at', 'reviewed_by', 'review_note'}
            and isinstance(source['reviewed_by'], str) and bool(source['reviewed_by'].strip())
            and isinstance(source['review_note'], str)
            and instant(source['reviewed_at']).startswith('2026-12-29T13:40:56.')
            and instant(activity['reviewed_at']) == instant(source['reviewed_at'])
            and activity['reviewed_by'] == source['reviewed_by']
            and (activity.get('review_note') or '') == source['review_note'],
            'Exact original approval metadata required')
    document = activity['reflection_payload']
    if isinstance(document, str):
        document = json.loads(document)
    doc = document['full_submission']
    require(doc['monthlyAssignment']['month'] == MONTH and doc['ksbCodes'] == CODES
            and doc['ksbWeights'] == {}, 'Original month or KSB source changed')


def verify_signed_captures(captures):
    """Confirm the original signed October included the SAME pending activity."""
    require(len(captures) == 2 and {x['report_month'] for x in captures} == set(MONTHS),
            'Both original learner signature captures required')
    for capture in captures:
        month = capture['report_month']
        signature_id, digest, capture_md5, row_count = SIGNATURES[month]
        require(int(capture['id']) == signature_id and capture['signer_role'] == 'learner'
                and capture['review_confirmed'] is True and capture['snapshot_digest'] == digest,
                'Signature identity or digest changed')
        raw = capture['signature_data']
        require(isinstance(raw, str) and hashlib.md5(raw.encode()).hexdigest() == capture_md5,
                'Original signature capture changed')
        rows = json.loads(raw)['rows']
        require(isinstance(rows, list) and len(rows) == row_count, 'Original captured rows changed')
        refs = {f'canonical:reflection:{REFLECTION}', f'reflection:{REFLECTION}', f'extra:{ACTIVITY}'}
        matches = [row for row in rows if row.get('source_ref') in refs
                   or row.get('progress_id') in refs or row.get('title') == TITLE]
        if month == MONTH:
            require(len(matches) == 1 and matches[0].get('source_ref') == f'canonical:reflection:{REFLECTION}'
                    and matches[0].get('progress_id') == f'reflection:{REFLECTION}'
                    and matches[0].get('title') == TITLE
                    and matches[0].get('accepted') is False
                    and Decimal(str(matches[0].get('actual_hours'))) == Decimal(9)
                    and matches[0].get('reporting_month') == MONTH,
                    'October did not capture the exact nine-hour pending row')
        else:
            require(not matches, 'Unexpected duplicate in November capture')


def verify_locked_new_approval(cursor, activity, owner, seconds, month, receipt):
    """Only the offline one-shot driver supplies the receipt; caller owns transaction."""
    from django.conf import settings
    from django.db import connections
    require_dev_hosts(settings.DATABASES)
    require(connections['enrolment'].in_atomic_block, 'Caller must own the Dev transaction')
    validate_claim(activity, owner, seconds, month, receipt)
    # Caller must have acquired the canonical scope locks before pending row changes.
    from .finalization_locks import lock_scopes
    lock_scopes(cursor, [(OWNER, m) for m in MONTHS])
    cursor.execute("""SELECT uuid::text,enrolment_id,learner_type,standard_ref,standard_version
        FROM "Learner".learners WHERE id=%s FOR SHARE""", [OWNER])
    identity = cursor.fetchone()
    require(identity is not None and str(identity[0]) == OWNER_UUID
            and int(identity[1]) == ENROLMENT and identity[2] == 'commercial'
            and identity[3] == 'ST0845' and str(identity[4]) == '1.1',
            'Canonical UUID or standard version changed')
    cursor.execute("""SELECT id,report_month,signer_role,review_confirmed,snapshot_digest,
            signature_data::text AS signature_data
        FROM "Learner".learner_monthly_signatures
        WHERE learner_id=%s AND report_month IN (%s,%s)
        ORDER BY report_month,id FOR SHARE""", [OWNER, *MONTHS])
    cols = [c[0] for c in cursor.description]
    verify_signed_captures([dict(zip(cols, row)) for row in cursor.fetchall()])
    cursor.execute("""SELECT report_month,month_status FROM "Learner".learner_monthly_targets
        WHERE learner_id=%s AND report_month IN (%s,%s) ORDER BY report_month FOR SHARE""",
        [OWNER, *MONTHS])
    require(cursor.fetchall() == [(m, 'partially_signed') for m in MONTHS], 'Protected month state changed')
    cursor.execute("""SELECT count(*) FROM "Learner".manual_month_finalization_events
        WHERE learner_id=%s AND report_month IN (%s,%s)""", [OWNER, *MONTHS])
    require(cursor.fetchone()[0] == 0, 'Separate administrative finalization exists')
    cursor.execute("""SELECT md5((reflection_payload->'full_submission')::text)
        FROM "Learner".extra_activities WHERE id=%s AND learner_id=%s""", [ACTIVITY, OWNER])
    require(cursor.fetchone()[0] == DOC_MD5, 'Source document hash changed')


def create_allocation_receipt(entry):
    """Call only on the exact inserted canonical row; save privately, never commit."""
    from .verified_month_allocations import identity_digest
    require(int(entry['learner_id']) == OWNER and entry['kind'] == 'extra_activity'
            and entry['source_system'] == 'extra_activities' and entry['source_activity_id'] == f'extra:{ACTIVITY}'
            and entry['canonical_activity_key'] == f'extra_activities:{ACTIVITY}'
            and entry['source_attempt_key'] == '' and entry['accepted'] is True
            and entry.get('deleted_at') is None and entry.get('declared_completed_at') is None
            and Decimal(str(entry['actual_seconds'])) == Decimal(SECONDS)
            and entry['reporting_month'] == MONTH and instant(entry['submitted_at']) == SUBMITTED,
            'Wrong inserted progress identity')
    return {'format': 1, 'id': int(entry['id']), 'full': identity_digest(entry),
            'compact': identity_digest(entry, compact=True)}


def preserves_late_approval_month(entry, *, databases=None, receipt_path=None):
    """Scope the allocation policy to one exact post-approval Progress identity."""
    if (entry.get('learner_id') != OWNER or entry.get('kind') != 'extra_activity'
            or entry.get('source_system') != 'extra_activities' or entry.get('accepted') is not True
            or entry.get('deleted_at') is not None or entry.get('reporting_month') != MONTH
            or entry.get('declared_completed_at') is not None
            or entry.get('actual_seconds') != SECONDS):
        return False
    if databases is None:
        from django.conf import settings
        databases = settings.DATABASES
    if not all(databases.get(a, {}).get('HOST') in ALLOWED_HOSTS
               and databases.get(a, {}).get('NAME') == 'neondb' for a in ('default', 'enrolment')):
        return False
    path = receipt_path or RECEIPT_PATH
    if not path.exists():
        return False
    receipt = json.loads(path.read_text(encoding='utf-8'))
    require(set(receipt) == {'format', 'id', 'full', 'compact'} and receipt['format'] == 1,
            'Malformed Milena private allocation receipt')
    if entry.get('id') != receipt['id'] or instant(entry.get('submitted_at')) != SUBMITTED:
        return False
    from .verified_month_allocations import identity_digest
    # Derive the only permitted full and compact identities rather than trusting
    # arbitrary hashes supplied by a receipt. Full row fields must match exactly.
    expected = {**entry, 'source_activity_id': f'extra:{ACTIVITY}', 'source_attempt_key': '',
                'canonical_activity_key': f'extra_activities:{ACTIVITY}'}
    require(receipt == create_allocation_receipt(expected), 'Allocation receipt identity mismatch')
    present = [k in entry for k in ('source_activity_id','source_attempt_key','canonical_activity_key')]
    return identity_digest(entry, compact=True) == receipt['compact'] and (
        not any(present) or (all(present) and identity_digest(entry) == receipt['full']))


def install_before_refresh(cursor, progress_id, installer):
    """Offline installer owns file rollback; verify real reader before cache refresh."""
    cursor.execute("""SELECT id,learner_id,kind,source_system,source_activity_id,
        source_attempt_key,canonical_activity_key,actual_seconds,accepted,deleted_at,
        reporting_month,submitted_at,declared_completed_at
        FROM "Learner".learner_progress_entries WHERE id=%s AND learner_id=%s""",
        [progress_id, OWNER])
    cols = [c[0] for c in cursor.description]
    rows = cursor.fetchall()
    require(len(rows) == 1, 'Inserted Progress identity missing before refresh')
    entry = dict(zip(cols, rows[0]))
    installer(create_allocation_receipt(entry))
    require(preserves_late_approval_month(entry), 'Full reader receipt did not activate')
    compact = {k: v for k, v in entry.items()
               if k not in ('source_activity_id', 'source_attempt_key', 'canonical_activity_key')}
    require(preserves_late_approval_month(compact), 'Compact reader receipt did not activate')
