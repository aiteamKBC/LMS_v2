"""Monthly-log payloads as every API may show them: private file references removed.

Owned by old_otjh; its views and learner_api's monthly logs both shape responses with these.
"""
from urllib.parse import urlencode


def safe_signature(signature):
    if not signature:
        return None
    return {'signed_at': signature['signed_at'], 'signer_name': signature['signer_name'],
            'url': f"/audit_api/old-otjh/signatures/{signature['file_id']}/"}


def public_state(data):
    # Strip private file references and historical signatures from every API.
    result = dict(data)
    for key in ('student_signature', 'coach_signature'):
        if key in result:
            result[key] = safe_signature(result[key])
    if 'months' in result:
        result['months'] = [public_state(m) for m in result['months']]
    return result


def public_detail(learner, data):
    for row in data.get('rows', []):
        for doc in row['documents']:
            if doc.get('source_evidence_id'):
                version = urlencode({'aptem_id': learner['aptem_id'], 'v': str(doc.get('source_updated_at') or '')})
                doc['url'] = f"/audit_api/old-otjh/source-documents/{row['id']}/{doc['source_evidence_id']}/{doc['source_kind']}/?{version}"
            else:
                doc['url'] = f"/audit_api/old-otjh/documents/{doc['id']}/?aptem_id={learner['aptem_id']}"
    return public_state(data)
