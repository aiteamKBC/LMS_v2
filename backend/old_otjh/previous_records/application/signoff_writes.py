"""Signature, learner signature and finalization writes."""
import base64
import json

from old_otjh.previous_records.domain.record_tables import (
    DB,
    FINALIZATIONS,
    SIGNOFFS,
    VERSION,
    programme_key,
)
from old_otjh.previous_records.infrastructure.finalization_locks import lock_finalization_scopes
from old_otjh.previous_records.infrastructure.query_transport import _query_alias, query


def save_signature(learner, month, role, name, file_id, digest):
    from learner_api.monthly_actual_cache import require_actuals_for_signing
    owner = lock_finalization_scopes(learner, [month])
    require_actuals_for_signing(owner['id'], month, database=_query_alias.get() or DB)
    url = f'/audit_api/old-otjh/signatures/{file_id}/'
    query(f'''INSERT INTO {SIGNOFFS} (learner_id, programme_key, report_month,
        signer_role, signer_name, review_confirmed, signature_data, signed_at,
        snapshot_hash, audit_version, signature_source_type,
        signature_source_document_id, updated_at)
        VALUES (%s,%s,%s,%s,%s,true,%s,now(),%s,%s,'transition',%s,now())
        ON CONFLICT (learner_id,programme_key,report_month,signer_role)
        DO UPDATE SET signer_name=excluded.signer_name, review_confirmed=true,
        signature_data=excluded.signature_data, signed_at=excluded.signed_at,
        snapshot_hash=excluded.snapshot_hash, audit_version=excluded.audit_version,
        signature_source_type=excluded.signature_source_type,
        signature_source_document_id=excluded.signature_source_document_id,
        updated_at=now()''', [str(learner['aptem_id']), programme_key(learner), month,
                             role, name, url, digest, VERSION, file_id])


def save_learner_signature(learner, name, image_bytes):
    # Store only the learner's newly confirmed, server-sanitized PNG capture.
    # Monthly signoffs retain their own immutable image and audit history.
    image = 'data:image/png;base64,' + base64.b64encode(image_bytes).decode('ascii')
    saved = query('''UPDATE enrolment."Created_users"
        SET "Learner_signature"=%s, "Learner_signature_name"=%s,
            "Learner_signature_saved_at"=now()
        WHERE id=%s AND ltrim(btrim(aptem_id), '0')=%s RETURNING id''',
        [image, name, learner['id'], str(learner['aptem_id'])])
    if len(saved) != 1:
        from old_otjh.service import identity_error
        identity_error()


def finalize(learner, month, digest, row_count, account, reason=None, metadata=None):
    owner = lock_finalization_scopes(learner, [month])
    # The existing table requires snapshot for finalized events. Only a digest
    # and scope metadata are stored: never copies of the source records.
    snapshot = {'schema': VERSION, 'aptem_id': learner.get('aptem_id'), 'month': month,
                'digest': digest, **(metadata or {})}
    query(f'''INSERT INTO {FINALIZATIONS} (learner_id,report_month,event_type,
        snapshot_hash,snapshot,row_count,actor,reason)
        VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s,%s)''',
        [owner['id'], month, 'reopened' if reason else 'finalized', digest,
         json.dumps(snapshot), row_count, f'login:{account.id}', reason])
