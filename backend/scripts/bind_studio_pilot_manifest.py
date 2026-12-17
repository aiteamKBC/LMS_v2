"""Read-only binding of the owner's fixed pilot scope to reconciled source IDs.

Run through manage.py shell ONLY after separately approved shared execution.
Writes a private local manifest; never approves a source in the database.
"""
import json
from pathlib import Path
from learner_api.studio_ai.knowledge.activation_review import check_target
from learner_api.studio_ai.knowledge.indexing import Indexer
from learner_api.studio_ai.knowledge.text import canonical,digest,normalize

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'docs/frontend-features/studio-ai/hybrid-rag'


def entries(indexer,dossier,approval):
    selected=dossier['sources']
    scope=[dict(key=s['canonical_key'],raw=s['raw_utf8_sha256'],text=s['text_hash'],scope=s['scope']) for s in selected]
    if digest(canonical(scope)).hex()!=approval['scope_sha256'] or not approval['ownership_attested'] or not approval['external_processing_approved']:
        raise ValueError('Owner approval does not cover this exact pilot')
    wanted={s['canonical_key']:s for s in selected}
    rows=indexer.store.rows('''SELECT s.id,s.week_id,s.local_index_state,d.canonical_key,d.resolver_kind
      FROM studio_knowledge.source_associations s JOIN studio_knowledge.documents d ON d.id=s.document_id
      WHERE d.environment_namespace=%s AND s.module_id=%s''',[indexer.namespace,dossier['module_id']])
    result=[]
    for item in rows:
        if item['local_index_state']=='approved' and item['canonical_key'] not in wanted:
            raise ValueError('Another approved source exists in the pilot module; stop its worker and review')
        if item['canonical_key'] not in wanted:continue
        expected=wanted[item['canonical_key']]
        row=indexer.association(item['id'])
        source=indexer.catalog.lookup(row)
        if (row['state'] in ('withdrawn','quarantined') or item['resolver_kind']!='inline'
            or row['week_id']!=dossier['week_id'] or source is None
            or indexer.store.revision(row)!=bytes(row['canonical_revision_sha256'])
            or digest(source['value']).hex()!=expected['raw_utf8_sha256']
            or digest(normalize(source['value'],html=True)).hex()!=expected['text_hash']):
            raise ValueError('Approved pilot source changed; renewed scope review required')
        result.append(dict(source_id=str(row['id']),revision=bytes(row['canonical_revision_sha256']).hex(),
            storage_stamp=row['storage_stamp'],scope=expected['scope'],approval_ref=approval['reference'],external_processing=True))
    if len(result)!=47 or len({r['source_id'] for r in result})!=47:
        raise ValueError('Exactly 47 distinct approved identities must resolve')
    return result


def bind():
    check_target({'database':'neondb','branch_id':'br-raspy-sky-abvs8lq9'})
    dossier=json.loads((OUT/'pilot-candidate-manifest.json').read_text(encoding='utf-8'))
    approval=json.loads((OUT/'pilot-owner-approval.json').read_text(encoding='utf-8'))
    indexer=Indexer(modules=[dossier['module_id']])
    if indexer.namespace!='neon-development:br-raspy-sky-abvs8lq9':
        raise ValueError('Unexpected pilot namespace')
    result=entries(indexer,dossier,approval)
    path=ROOT/'backend/tmp/hybrid-rag-audit/pilot-approval.json'
    if path.exists():
        raise FileExistsError('Preserve the existing approval manifest; review it before replacement')
    path.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print('Bound 47 approved sources to private local manifest; no database writes.')
