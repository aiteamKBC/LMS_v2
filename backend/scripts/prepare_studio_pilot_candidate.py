"""Offline, unapproved pilot dossier from the completed inventory snapshot only.

No DB, downloads, embedding calls or approval writes. Source body text is never
exported. A candidate manifest is NOT an executable rights approval manifest.
"""
import json
import re
import socket
import sys
from collections import Counter
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend'),str(ROOT/'backend/tmp/hybrid-rag-tools')]
OUT=ROOT/'docs/frontend-features/studio-ai/hybrid-rag'
MODULE='MOD-202610042359447369635E44A6808359'
WEEK='WEEK-202610042359186510ZPSEE'


def main():
    from learner_api.studio_ai.knowledge.text import normalize,digest,chunks,excluded,canonical,CHUNKER,NORMALIZER
    from learner_api.studio_ai.knowledge.catalog import safe,withheld
    data=json.loads((ROOT/'backend/tmp/hybrid-rag-audit/eligible-source-input.json').read_text(encoding='utf-8'))
    sources=json.loads((OUT/'source-associations.json').read_text(encoding='utf-8'))
    texts=json.loads((OUT/'text-hash-manifest.json').read_text(encoding='utf-8'))
    rows={r['id']:r for r in data['rows']}
    weeks={w['id']:w for w in data['weeks']}
    points={p['week_id']:json.loads(p['points_json']) for p in data['points']}
    kinds={'weekly_introduction','learning_outcomes','point_name','point_or_component_description','authored_reading','video_lesson_text'}
    reject=re.compile(r'book|chapter|extended|reference|assessment|answer|attendance|reflection|directed practice|apply the week|song|podcast',re.I)
    selected=[];unique={}
    for source in sources:
        if source['module_id']!=MODULE or source['week_id']!=WEEK or source['kind'] not in kinds:
            continue
        row=rows.get(source['component_id'])
        if row:
            if reject.search(row['title']):continue
            assert safe(dict(row,settings_json=row['settings']))
            raw=row['description'] if source['locator']=='description' else row['settings'][source['locator']]
            title=row['title']
        elif source['kind']=='point_name':
            point=next(p for p in points[WEEK] if 'point:'+p['id']==source['locator'])
            raw=point['title'];title=raw
        else:
            raw=weeks[WEEK][source['locator']];title=source['kind']
            if isinstance(raw,list):
                raw='\n'.join(v if isinstance(v,str) else str(v.get('text') or v.get('description') or v.get('title') or '') for v in raw)
        text=normalize(raw,html=True)
        assert not excluded(text)
        assert digest(text).hex()==source['text_hash'], 'Snapshot text drift'
        actual=[dict(hash=c['text_sha256'].hex(),tokens=c['token_count'],bytes=len(c['text'].encode('utf8'))) for c in chunks(text)]
        assert actual==texts[source['text_hash']]['chunks'], 'Chunk recipe drift'
        unique.update({c['hash']:c for c in actual})
        selected.append(dict(source,title=title,resolver='inline',
            canonical_key=canonical([MODULE,WEEK,source['component_id'],source['locator']]),
            raw_utf8_sha256=digest(raw).hex(),
            scope={'spans':[dict(section=source['locator'],char_start=0,char_end=len(text))]},
            chunks=actual,ownership_verified=False,external_processing_approved=False,approval_ref=None))
    assert len(withheld())==25
    assert all(s['resolver']=='inline' for s in selected)
    assert 100<=len(unique)<=300
    scope_digest=digest(canonical([dict(key=s['canonical_key'],raw=s['raw_utf8_sha256'],text=s['text_hash'],scope=s['scope']) for s in selected])).hex()
    approval_path=OUT/'pilot-owner-approval.json'
    approved=False
    if approval_path.exists():
        approval=json.loads(approval_path.read_text(encoding='utf-8'))
        assert approval['scope_sha256']==scope_digest, 'Approval does not cover these exact sources'
        assert approval['source_count']==len(selected) and approval['chunk_count']==len(unique)
        assert approval['execution_authorized'] is False
        approved=approval['ownership_attested'] and approval['external_processing_approved']
        for s in selected:
            s.update(ownership_verified=approved,external_processing_approved=approved,approval_ref=approval['reference'])
    result=dict(status='RIGHTS_APPROVED_LIVE_EXECUTION_BLOCKED' if approved else 'PENDING_SOURCE_RIGHTS_AND_EXTERNAL_PROCESSING_APPROVAL',
        module_id=MODULE,week_id=WEEK,week_title='Week 13 — Engagement and Communications Delivery',
        approved_sources=len(selected) if approved else 0,approved_chunks=len(unique) if approved else 0,
        approved_tokens=sum(c['tokens'] for c in unique.values()) if approved else 0,
        approval_scope_sha256=scope_digest,live_execution_authorized=False,
        candidate_sources=len(selected),candidate_component_ids=sorted({s['component_id'] for s in selected if s['component_id']}),
        candidate_unique_chunks=len(unique),candidate_unique_text_sections=len({s['text_hash'] for s in selected}),
        candidate_embedding_tokens=sum(c['tokens'] for c in unique.values()),
        candidate_text_bytes=sum(c['bytes'] for c in unique.values()),
        candidate_embedding_cost_usd=f"{sum(c['tokens'] for c in unique.values())*0.02/1000000:.8f}",
        categories=dict(Counter(s['kind'] for s in selected)),normalizer=NORMALIZER,chunker=CHUNKER,
        withheld_file_objects_included=0,sources=selected)
    (OUT/'pilot-candidate-manifest.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    header=['# Pilot source identities','',
        ('Owner-attested ownership and external-processing approval are recorded in `pilot-owner-approval.json`. Shared writes and live execution are NOT authorized.' if approved else 'Ownership and external-processing approval remain pending.')+' No file document is included.','',
        '| Component ID (empty = week/Point) | Exact field | Normalized text SHA-256 | Chunks / tokens before cross-source dedup |',
        '| --- | --- | --- | --- |']
    for s in selected:
        header.append(f"| {s['component_id'] or '—'} | {s['locator']} | `{s['text_hash']}` | {len(s['chunks'])} / {sum(c['tokens'] for c in s['chunks'])} |")
    (OUT/'pilot-source-identities.md').write_text('\n'.join(header)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k not in ('sources','candidate_component_ids')},indent=2))


if __name__=='__main__':
    with patch.object(socket.socket,'connect',side_effect=AssertionError('Offline pilot preparation forbids network')):
        main()
