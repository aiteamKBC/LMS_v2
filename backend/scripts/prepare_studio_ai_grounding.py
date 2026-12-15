"""Prepare exact local excerpts for owner review. Never invokes a model.

Read-only verified Dev connection; no Django settings/startup hooks. Writes only
bounded excerpt fixtures and approval metadata into the ignored local evidence area.
"""
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit, unquote
import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from learner_api.studio_ai.sources import normalized_settings, plain, protected

OUTPUT = ROOT / 'docs/frontend-features/studio-ai/grounding-acceptance'
OUTPUT.mkdir(parents=True, exist_ok=True)
IDS = [
    'R26P-B-M158832', 'R26P-B-M158984', 'COMP-KBC-NARR-RISK-W01-P01-MAIN',
    'COMP-M01-W02-P01-READING', 'COMP-M01-W02-P01-AUDIOBOOK',
    'COMP-M01-W02-P02-READING', 'COMP-KBC-NARR-PMP-W02-P02-MAIN',
    'COMP-KBC-NARR-5DC35E09283BED6450A2A088554335D9',
]
lines = (ROOT / 'backend/.env').read_text().splitlines()
value = next(line.split('=', 1)[1].strip().strip('"\'') for line in lines if line.startswith('NEW_ENDPOINT_URL='))
url = urlsplit(value)
assert url.hostname == 'ep-odd-grass-ab4t9q2o-pooler.eu-west-2.aws.neon.tech' and url.path == '/neondb'
keys = ['readingContent', 'transcript', 'pointNumber', 'source_content_type', 'sourceReadingComponentIds',
        'masterstudySectionId', 'sourceSectionTitle', 'legacySettings', 'navigationOnly']
fields = ','.join(f"'{key}',c.settings_json->'{key}'" for key in keys)
with psycopg.connect(host=url.hostname, dbname='neondb', user=unquote(url.username), password=unquote(url.password),
        sslmode='require', connect_timeout=15, options='-c default_transaction_read_only=on', row_factory=dict_row) as conn:
    guard = conn.execute("SELECT current_database() AS database, current_setting('neon.branch_id') AS branch, current_setting('transaction_read_only') AS readonly").fetchone()
    assert guard == {'database': 'neondb', 'branch': 'br-raspy-sky-abvs8lq9', 'readonly': 'on'}
    conn.execute('SET LOCAL statement_timeout=15000')
    rows = conn.execute(f'''SELECT c.id,c.module_catalogue_id,c.week_id,c.type,c.title,
        m.title AS module_title,w.title AS week_title,w.week_number,
        jsonb_build_object({fields}) AS settings
        FROM curriculum.components c
        JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
        JOIN curriculum.modules m ON m.module_catalogue_id=c.module_catalogue_id
        WHERE c.id=ANY(%s) AND c.type IN ('reading','podcast')
          AND lower(btrim(coalesce(c.status,'')))<>'inactive'
          AND lower(btrim(coalesce(w.status,'')))<>'inactive'
          AND lower(btrim(coalesce(m.status,'')))<>'inactive'
        ORDER BY c.module_catalogue_id,c.display_order,c.id''', [IDS]).fetchall()
materials, unavailable = [], []
for row in rows:
    settings = normalized_settings(row.pop('settings'))
    if settings.get('navigationOnly') is True or protected(row['title'], settings):
        unavailable.append({'id': row['id'], 'reason': 'protected_or_navigation_only'}); continue
    field = 'transcript' if row['type'] == 'podcast' else 'readingContent'
    text = plain(settings.get(field))
    if not text:
        unavailable.append({'id': row['id'], 'reason': 'no_stored_text'}); continue
    # Keep complete source sentences/paragraphs where practical, within 1000 chars.
    excerpt = text[:1000]
    boundary = max(excerpt.rfind('. '), excerpt.rfind('\n'))
    if boundary > 450:
        excerpt = excerpt[:boundary + 1]
    blocked = bool(re.search(r'\b(answer\s*key|model\s*answers?|correct\s*answers?|assessment\s*solutions?|marking\s*scheme)\b', excerpt, re.I))
    personal = bool(re.search(r'\b[^\s@]+@[^\s@]+\.[^\s@]+\b|\b\d{10,}\b', excerpt))
    if blocked or personal:
        unavailable.append({'id': row['id'], 'reason': 'requires_manual_content_review'}); continue
    materials.append({**row, 'field': field, 'reference': 'Transcript excerpt' if field == 'transcript' else 'Reading excerpt',
        'pointNumber': settings.get('pointNumber'), 'sectionId': settings.get('masterstudySectionId'),
        'sectionTitle': settings.get('sourceSectionTitle'), 'readingComponentIds': settings.get('sourceReadingComponentIds') or [],
        'excerpt': excerpt, 'characters': len(excerpt), 'sha256': hashlib.sha256(excerpt.encode()).hexdigest()})
payload = {'status': 'awaiting_owner_material_and_retention_approval', 'databaseGuard': guard,
    'model': 'gpt-5.4-mini', 'maximumTurns': 8, 'maximumProviderRequests': 18,
    'maximumCompletionTokensPerRequest': 1200, 'maximumUniqueExcerptCharacters': 8000,
    'providerFileUploads': False, 'store': False, 'materials': materials, 'unavailable': unavailable}
raw = json.dumps(payload, ensure_ascii=False, indent=2)
(OUTPUT / 'proposed-excerpts.json').write_text(raw, encoding='utf-8')
digest = hashlib.sha256(raw.encode()).hexdigest()
summary = {**{k:v for k,v in payload.items() if k not in ('materials',)},
    'manifestSha256': digest, 'materials': [{k:v for k,v in m.items() if k != 'excerpt'} for m in materials]}
(OUTPUT / 'approval-manifest.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
review = ['# Proposed AI-03 live excerpts', '', 'PENDING OWNER APPROVAL — no curriculum has been sent to OpenAI by this preparation.', '',
    f'Manifest SHA-256: `{digest}`', '', 'Only the following exact excerpts may be transmitted after approval. No complete documents, learner records, assessment answers or file uploads.', '']
for material in materials:
    review += [f"## {material['module_title']} — {material['title']}", '',
        f"Component: `{material['id']}` · Week: `{material['week_id']}` · {material['reference']} · {material['characters']} characters", '',
        '```text', material['excerpt'], '```', '']
review += ['## Retention and request limits', '',
    'Planned cap: 8 learner turns / 18 provider requests, no automatic retries, 1,200 completion tokens per request. Stop at either cap. Synthetic identities only.', '',
    '`store=False` and no Files/Vector Store/Conversation APIs. Project-level retention and data-sharing configuration are not verified from the API key; owner confirmation or visible project settings evidence is required.', '',
    'OpenAI documents default abuse-monitoring retention of up to 30 days (with legal/security exceptions), separate from response storage. Approved ZDR/MAM controls may change that. API training sharing is opt-in.', '',
    'Reference: https://developers.openai.com/api/docs/guides/your-data', '',
    'Owner must confirm both that these exact materials are permitted for external processing and the applicable project retention/data-sharing policy. Approval is not inferred from this generated file.']
(OUTPUT / 'owner-review.md').write_text('\n'.join(review)+'\n', encoding='utf-8')
print(json.dumps({'status':payload['status'], 'guard':guard, 'manifestSha256':digest,
    'materials':[{'id':m['id'],'title':m['title'],'characters':m['characters'],'field':m['field']} for m in materials],
    'unavailable':unavailable, 'providerCalls':0}, indent=2))
