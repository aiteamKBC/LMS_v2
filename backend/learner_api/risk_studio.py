"""Reviewed Risk source identities, applied only to assigned Studio activities.

The catalogue records the Dev curriculum inspection (15 December 2026).
It is presentation evidence, never an assignment list or a completion rule.
"""
import json
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .presentation_json import presentation_object

CATALOGUE = json.loads(Path(__file__).with_name('risk_studio_catalogue.json').read_text(encoding='utf8'))
RISK_MODULES = frozenset(CATALOGUE['modules'])


def authored_settings(settings):
    direct = presentation_object(settings)
    legacy = presentation_object(direct.get('legacySettings'), max_layers=2)
    return {**legacy, **{key: value for key, value in direct.items() if value is not None}}


def risk_studio_fields(module_id, settings):
    if module_id not in RISK_MODULES:
        return {}
    data = authored_settings(settings)
    week = data.get('teachingWeek')
    if type(week) is not int or not 1 <= week <= 14:
        return {}
    guide = data.get('navigationOnly') is True
    section_id = data.get('sourceSectionId') if guide else data.get('masterstudySectionId')
    if type(section_id) is not int or (not guide and data.get('masterstudyCourseId') != CATALOGUE['courseId']):
        return {}
    section = CATALOGUE['sections'].get(str(section_id))
    if not section or section['teachingWeek'] != week:
        return {}
    result = {'sectionId': str(section_id), 'sectionTitle': section['title'], 'sectionKind': section['kind']}
    material = data.get('masterstudyMaterialId')
    weekly = CATALOGUE['weekly'].get(str(material)) if type(material) is int else None
    if (not guide and weekly and weekly['sectionId'] == section_id and weekly['teachingWeek'] == week
            and data.get('pointNumber') is None and not data.get('source_content_type')):
        result['weeklyRole'] = weekly['role']
    return result


def risk_poster_url_matches(module_id, metadata, url):
    if module_id not in RISK_MODULES or metadata.get('studio', {}).get('weeklyRole') != 'poster':
        return False
    section = metadata['studio'].get('sectionId')
    if not isinstance(url, str):
        return False
    try:
        filename = unquote(urlsplit(url).path).rsplit('/', 1)[-1]
    except ValueError:
        return False
    # Migrated files retain the source filename behind a digest prefix.
    return any(row['role'] == 'poster' and str(row['sectionId']) == section
               and (filename == row['filename'] or filename.endswith('-' + row['filename']))
               for row in CATALOGUE['weekly'].values())


def risk_reading_relationships(rows, module_id, week_id):
    if module_id not in RISK_MODULES:
        return {}
    owned = {row['id']: row for row in rows if row.get('module_catalogue_id') == module_id and row.get('week_id') == week_id}
    metadata = {cid: authored_settings(row['presentation']) for cid, row in owned.items()}
    readings = {cid for cid, row in owned.items() if row.get('type') == 'reading'
                and metadata[cid].get('navigationOnly') is not True
                and risk_studio_fields(module_id, row['presentation']).get('weeklyRole') != 'poster'}
    identities = {}
    for cid in readings:
        data = metadata[cid]
        identity = [data.get('masterstudySectionId'), data.get('masterstudyMaterialId'), data.get('teachingWeek')]
        if data.get('masterstudyCourseId') == CATALOGUE['courseId'] and all(type(value) is int for value in identity):
            identities.setdefault(tuple(identity), []).append(cid)
    result = {}
    for cid, row in owned.items():
        data = metadata[cid]
        if row.get('type') not in {'audio', 'podcast'} or 'sourceReadingComponentIds' not in data:
            continue
        refs = data['sourceReadingComponentIds']
        refs = refs if isinstance(refs, list) and all(isinstance(ref, str) for ref in refs) else []
        linked, missing = [], []
        for ref in refs:
            alias = CATALOGUE['readingAliases'].get(ref)
            matches = [ref] if ref in readings else identities.get(tuple(alias), []) if alias else []
            if len(matches) == 1:
                linked.extend(matches)
            else:
                missing.append(ref)
        result[cid] = {'readingIds': list(dict.fromkeys(linked)), 'unresolvedReferences': missing,
                       'status': 'partial' if linked and missing else 'mapped' if linked else 'unmatched'}
    return result
