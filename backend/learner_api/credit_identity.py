"""Owner-scoped historical credit aliases, shared by review and overall reads."""
import json

IDENTITY_NAMESPACE = 'otj-credit-identity-v1'
IDENTITY_RELATION = 'canonical_source_identity'


class LedgerOwnershipError(ValueError):
    """A related fact cannot be used for another learner's hours."""


def source_identity_keys(owner_id, record):
    """Keep source identities distinct from row IDs and scope them to the owner."""
    keys = set()
    parts = [record, *(record.get('sources') or []), *(record.get('source_identities') or [])]
    for part in parts:
        if not isinstance(part, dict):
            continue
        system, activity = part.get('source_system'), part.get('source_activity_id')
        if system and activity:
            keys.add(json.dumps([owner_id, 'source', str(system), str(activity)], separators=(',', ':')))
        payload = part.get('source_payload') or {}
        if isinstance(payload, str):
            payload = json.loads(payload)
        refs = [part.get('original_source_ref'), part.get('source_ref')]
        if isinstance(payload, dict):
            refs.append(payload.get('original_source_ref'))
        for ref in refs:
            if ref:
                keys.add(json.dumps([owner_id, 'original', str(ref)], separators=(',', ':')))
    return keys


def ledger_identity_keys(owner_id, record):
    """Collision keys for persisted awards, not a rule for selecting retakes.

    Keep the existing historical-import helper unchanged. A repeated source or
    canonical key can mean distinct allocations, so callers must report a
    conflict rather than silently selecting one row or summing both.
    """
    if record.get('learner_id') != owner_id:
        raise LedgerOwnershipError('Ledger owner mismatch')
    if not isinstance(record.get('sources', []), list) or not isinstance(record.get('historical_components', []), list):
        raise ValueError('Invalid lineage')
    for source in record.get('sources') or []:
        if not isinstance(source, dict):
            raise ValueError('Invalid source identity')
        if source.get('learner_id') != owner_id:
            raise LedgerOwnershipError('Source owner mismatch')
    keys = source_identity_keys(owner_id, record)
    keys.add(json.dumps([owner_id, 'original', f"progress:{record['id']}"], separators=(',', ':')))
    if record.get('canonical_activity_key'):
        keys.add(json.dumps([owner_id, 'canonical', record['canonical_activity_key']], separators=(',', ':')))
    for historical in record.get('historical_components') or []:
        if not isinstance(historical, dict):
            raise ValueError('Invalid historical identity')
        if historical.get('learner_id') != owner_id or historical.get('canonical_progress_id') != record['id']:
            raise LedgerOwnershipError('Historical source owner mismatch')
        keys.update(source_identity_keys(owner_id, historical))
    return keys
