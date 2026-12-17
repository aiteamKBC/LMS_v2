"""Check the local approval packet without DB access, SDK imports or network.

This is preparation evidence, never an approval record or a live result.
"""
import hashlib
import json
import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'docs/frontend-features/studio-ai/grounding-acceptance'
raw = (OUTPUT / 'proposed-excerpts.json').read_text(encoding='utf-8')
packet = json.loads(raw)
manifest = json.loads((OUTPUT / 'approval-manifest.json').read_text(encoding='utf-8'))
assert hashlib.sha256(raw.encode()).hexdigest() == manifest['manifestSha256']
assert packet['status'] == 'awaiting_owner_material_and_retention_approval'
assert packet['model'] == 'gpt-5.4-mini'
assert packet['store'] is False and packet['providerFileUploads'] is False
assert packet['maximumTurns'] == 8 and packet['maximumProviderRequests'] == 18
assert packet['maximumCompletionTokensPerRequest'] == 1200
assert packet['databaseGuard']['readonly'] == 'on'
assert len(packet['materials']) == 5
assert len({m['id'] for m in packet['materials']}) == 5
assert len({m['module_catalogue_id'] for m in packet['materials']}) == 2
for material, metadata in zip(packet['materials'], manifest['materials']):
    assert {k:v for k,v in material.items() if k != 'excerpt'} == metadata
    assert len(material['excerpt']) == material['characters'] <= 1000
    assert hashlib.sha256(material['excerpt'].encode()).hexdigest() == material['sha256']
    assert material['type'] in ('reading', 'podcast')
    assert material['field'] in ('readingContent', 'transcript')
    assert not re.search(r'\b(answer\s*key|model\s*answers?|correct\s*answers?|assessment\s*solutions?|marking\s*scheme)\b', material['excerpt'], re.I)
total = sum(m['characters'] for m in packet['materials'])
assert total <= packet['maximumUniqueExcerptCharacters']

# Match first-declaration/process-environment precedence without displaying values.
config = dict(os.environ)
for line in (ROOT / 'backend/.env').read_text().splitlines():
    if '=' not in line or line.lstrip().startswith('#'):
        continue
    key, value = line.split('=', 1)
    if key.strip() in ('STUDIO_AI_API_KEY', 'STUDIO_AI_MODEL', 'STUDIO_AI_CONTENT_PROVIDER_ENABLED'):
        config.setdefault(key.strip(), value.strip().strip('"\''))
assert config.get('STUDIO_AI_API_KEY'), 'Configured provider key missing'
assert config.get('STUDIO_AI_MODEL') == packet['model'], 'Configured model differs from proposed model'
assert config.get('STUDIO_AI_CONTENT_PROVIDER_ENABLED') != '1', 'Content transmission is already enabled; investigate before proceeding'
result = dict(status='prepared; awaiting explicit owner approval', providerCalls=0,
    configuredModel=packet['model'], keyPresent=True, contentTransmissionEnabled=False,
    materialCount=len(packet['materials']), excerptCharacters=total,
    manifestSha256=manifest['manifestSha256'], maximumTurns=8, maximumProviderRequests=18,
    projectRetention='not verified', trainingDataSharing='not verified',
    materialPermission='owner confirmation required',
    note='Checks prove packet integrity and local configuration only; automated marker checks do not replace owner content review.')
(OUTPUT / 'preflight-results.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
print(json.dumps(result, indent=2))
