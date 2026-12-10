"""Read-only editorial metadata for already-authorized weekly activities."""
from curriculum_api.week_visibility import visible_child_sql, visible_week_sql

from . import canonical_learning
from .module_placement_sql import current_module_sql
from .point_structure import point_projection
from .presentation_json import presentation_object
from .weekly_poster import poster_fields


def presentation_fields(settings):
    settings = presentation_object(settings)
    legacy = presentation_object(settings.get('legacySettings'), max_layers=2)
    authored = {**legacy, **{key: value for key, value in settings.items() if value is not None}}
    result = point_projection(settings)
    role = authored.get('source_content_type')
    if isinstance(role, str) and 0 < len(role) <= 180:
        result['sourceContentType'] = role
    reading_ids = authored.get('sourceReadingComponentIds')
    if isinstance(reading_ids, list) and all(isinstance(value, str) and 0 < len(value) <= 180 for value in reading_ids):
        result['sourceReadingComponentIds'] = list(dict.fromkeys(reading_ids))
    return result


def studio_fields(settings, title):
    settings = presentation_object(settings)
    legacy = presentation_object(settings.get('legacySettings'), max_layers=2)
    authored = {**legacy, **{key: value for key, value in settings.items() if value is not None}}
    result = {}
    if authored.get('navigationOnly') is True:
        result['navigationOnly'] = True
        result['guideTitle'] = title
    section = authored.get('sourceSectionTitle')
    if isinstance(section, str) and len(section) <= 500:
        result['sourceSectionTitle'] = section
    material = authored.get('masterstudyMaterialId')
    if type(material) is int and material > 0:
        result['sourceMaterialId'] = material
    return {'studio': result} if result else {}


def weekly_presentation(module_id, week_id, activity_ids, *, studio=False):
    """Physical IDs only: never look up another curriculum copy by source key."""
    if not module_id or not week_id or not activity_ids:
        return {}
    extra_select = '''c.title, jsonb_build_object(
        'resourceUrl', c.settings_json->'resourceUrl',
        'presentationUrl', c.settings_json->'presentationUrl',
        'externalUrl', c.settings_json->'externalUrl',
        'fileUrl', c.settings_json->'fileUrl',
        'uploadedFileUrl', c.settings_json->'uploadedFileUrl',
        'url', c.settings_json->'url',
        'sourceType', c.settings_json->'sourceType',
        'powerpointSource', c.settings_json->'powerpointSource',
        'readingSource', c.settings_json->'readingSource',
        'uploadSource', c.settings_json->'uploadSource') AS poster_resources,''' if studio else ''
    extra_settings = "'navigationOnly',c.settings_json->'navigationOnly','sourceSectionTitle',c.settings_json->'sourceSectionTitle','masterstudyMaterialId',c.settings_json->'masterstudyMaterialId'," if studio else ''
    rows = canonical_learning.query(f'''SELECT c.id, {extra_select}jsonb_build_object(
        {extra_settings}
        'source_content_type', c.settings_json->'source_content_type',
        'pointNumber', c.settings_json->'pointNumber',
        'sourceReadingComponentIds', c.settings_json->'sourceReadingComponentIds',
        'legacySettings', c.settings_json->'legacySettings') AS presentation
        FROM curriculum.components c
        JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
        JOIN curriculum.modules m ON m.module_catalogue_id=c.module_catalogue_id
        WHERE c.module_catalogue_id=%s AND c.week_id=%s AND c.id=ANY(%s)
          AND {visible_child_sql('c')} AND {visible_week_sql('w')} AND {current_module_sql('m')}''',
        [module_id, week_id, activity_ids])
    result = {}
    for row in rows:
        if row['id'] not in activity_ids:
            continue
        fields = presentation_fields(row['presentation'])
        if studio:
            fields.update(studio_fields(row['presentation'], row['title']))
            resources = presentation_object(row.get('poster_resources'))
            resources['legacySettings'] = presentation_object(row['presentation']).get('legacySettings')
            poster = poster_fields(module_id, week_id, row['id'], fields, resources)
            if poster:
                fields.setdefault('studio', {})['poster'] = poster
        result[row['id']] = fields
    return result
