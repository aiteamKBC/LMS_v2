"""Owner-scoped historical credit aliases, shared by review and overall reads."""
import json

IDENTITY_NAMESPACE = 'otj-credit-identity-v1'
IDENTITY_RELATION = 'canonical_source_identity'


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
