"""Local pilot-export audit. No settings/.env, DB connection, provider or writes outside docs.

Reads prior read-only Dev curriculum exports. Writes aggregate coverage only,
never curriculum excerpts, source URLs, credentials or learner data.
"""
import collections
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from learner_api.studio_ai import sources


def read(path):
    return json.loads((ROOT / path).read_text(encoding='utf-8-sig'))


def coverage(rows):
    counts = collections.Counter()
    for row in rows:
        settings = sources.normalized_settings(row.get('settings_json') or row.get('settings'))
        counts['components'] += 1
        counts['type:' + row['type']] += 1
        if row['type'] not in sources.SAFE_TYPES or settings.get('navigationOnly') is True or sources.protected(row['title'], settings):
            counts['excluded_type_or_protected'] += 1
            continue
        counts['eligible_type'] += 1
        if any(sources.plain(settings.get(k)) for k in sources.TEXT_KEYS):
            counts['export_contains_authored_text'] += 1
        paths = [sources.upload_path(settings.get(k)) for k in sources.RESOURCE_KEYS]
        if any(paths):
            counts['recognized_curriculum_document_path'] += 1
        else:
            counts['no_recognized_document_path_in_export'] += 1
        if settings.get('transcript'):
            counts['export_contains_transcript'] += 1
    return dict(counts)


result = {'provenance': 'Existing read-only Dev curriculum exports from Risk and Stakeholder Studio audits; not a fresh database inventory.',
    'limitation': 'Some exports project metadata only. Missing body/transcript fields do not prove absence in the database. Path recognition does not prove storage access or extractability.'}
risk = read('.local/risk-studio/source.json')
result['risk'] = {'modules': [r['module_catalogue_id'] for r in risk['modules']],
    'weeks': len(risk['weeks']), **coverage(risk['components'])}
result['risk_full_settings_sample'] = coverage(read('.local/risk-studio/extra.json'))
projected = read('.local/stakeholder-essentials/projected-source.json')
settings = {r['id']: r['settings'] for week in read('.local/stakeholder-essentials/source-settings.json') for r in week['settings']}
stakeholder_rows = [{**a, 'settings': settings.get(a['id'], {})} for week in projected for a in week['activities']]
result['stakeholder'] = {'modules': sorted({w['moduleId'] for w in projected}),
    'weeks': len(projected), **coverage(stakeholder_rows)}
result['point_membership'] = {
    'stakeholder_points': sum(len(w['points']) if isinstance(w['points'], list) else 0 for w in projected),
    'risk_authored_week_configs': len(risk['points']),
    'risk_section_metadata': sum(bool(sources.normalized_settings(r['settings_json']).get('masterstudySectionId')) for r in risk['components'])}
result['local_pdf_extraction'] = []
for name in ['.local/stakeholder-conversations/reading.pdf', '.local/stakeholder-conversations/poster.pdf', '.local/risk-studio/week01-poster.pdf']:
    path = ROOT / name
    if not path.exists():
        continue
    item = {'artifact': name, 'bytes': path.stat().st_size}
    if path.stat().st_size > sources.MAX_FILE_BYTES:
        item['status'] = 'excluded_by_file_budget'
    else:
        started = time.perf_counter()
        sections, gaps = sources.document_sections(path.read_bytes(), 'pdf')
        item.update(status='extracted' if sections else 'no_text', textPages=len(sections),
            references=[ref for ref, _ in sections], characters=sum(len(text) for _, text in sections),
            gaps=gaps, localExtractionMs=round((time.perf_counter()-started)*1000, 2))
    result['local_pdf_extraction'].append(item)
output = ROOT / 'docs/frontend-features/studio-ai/ai03-evidence'
output.mkdir(parents=True, exist_ok=True)
(output / 'pilot-coverage.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
print(json.dumps(result, indent=2))
