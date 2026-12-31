"""Read-only editorial metadata for already-authorized weekly activities."""
import re

from curriculum_api.week_visibility import visible_child_sql, visible_week_sql

from . import canonical_learning
from .module_placement_sql import current_module_sql
from .point_structure import point_projection
from .presentation_json import presentation_object
from .weekly_poster import poster_fields, weekly_cover_fields
from .risk_studio import risk_reading_relationships, risk_studio_fields

STAKEHOLDER_MODULES = frozenset({
    'MOD-KBC-PMP-M01-SMR',
    'MOD-202610042359447369635E44A6808359',
    'MOD-202612032207125533093DC31D46D67A',
})
WEEKLY_ROLES = frozenset({'poster', 'song', 'podcast', 'chapter_reading', 'teaching_slides', 'chapter_overview'})


def _authored_settings(settings):
    settings = presentation_object(settings)
    legacy = presentation_object(settings.get('legacySettings'), max_layers=2)
    return {**legacy, **{key: value for key, value in settings.items() if value is not None}}


def _optional_quiz(settings):
    """Explicit authored classification only; missing metadata retains legacy behavior."""
    authored = _authored_settings(settings)
    if type(authored.get('required')) is bool:
        return authored['required'] is False
    return (authored.get('optional') is True
            or authored.get('countsTowardsRequiredCompletion') is False
            or str(authored.get('requirement') or '').strip().lower() == 'optional')


def studio_reading_relationships(rows, module_id, week_id):
    """Resolve to assigned physical IDs within this copy, never across copies.

    Existing explicit reading references remain authoritative. A copied source
    reference can resolve through a unique canonical source identifier. Only the
    verified Stakeholder audiobook convention permits a parent-based fallback.
    Asset IDs, Point numbers and publication batches alone never select readings.
    """
    if module_id not in STAKEHOLDER_MODULES:
        return risk_reading_relationships(rows, module_id, week_id)
    owned = {row['id']: row for row in rows if row.get('module_catalogue_id') == module_id
             and row.get('week_id') == week_id}
    metadata = {cid: _authored_settings(row['presentation']) for cid, row in owned.items()}
    readings = {cid: row for cid, row in owned.items() if row.get('type') == 'reading'
                and metadata[cid].get('source_content_type') != 'poster'
                and metadata[cid].get('navigationOnly') is not True}

    def source_key(authored):
        keys = {authored[key] for key in ('sourceMaterialKey', 'canonical_component_id', 'canonical_activity_id')
                if isinstance(authored.get(key), str) and authored[key]}
        # Conflicting source identities are not a verified alias.
        return next(iter(keys)) if len(keys) == 1 else None

    aliases = {}
    for cid in readings:
        authored = metadata[cid]
        key = source_key(authored)
        role = authored.get('source_content_type')
        if key and isinstance(role, str) and role in {'point_reading', 'extended_reading', 'shared_reading', 'shared_chapter_reading', 'chapter_reading', 'case_reading'}:
            aliases.setdefault(key, []).append(cid)
            aliases.setdefault(f'COMP-{key}', []).append(cid)
    result = {}
    for cid, row in owned.items():
        authored = metadata[cid]
        role = authored.get('source_content_type')
        if not isinstance(role, str):
            role = None
        if row.get('type') not in {'audio', 'podcast'} or authored.get('navigationOnly') is True:
            continue
        if role in WEEKLY_ROLES:
            # Genuine weekly podcasts must never become reading companions.
            result[cid] = {'readingIds': [], 'status': 'weekly', 'unresolvedReferences': []}
            continue
        if not (role in {'audiobook', 'point_narrated'} or authored.get('bookNarrationAssetId')
                or 'sourceReadingComponentIds' in authored or 'readingSourceId' in authored):
            continue
        linked, missing, ambiguous = [], [], False
        if 'sourceReadingComponentIds' in authored or 'readingSourceId' in authored:
            # Some imported audiobooks declare one explicit source reading.
            # An authored list (including an explicit clear) takes precedence.
            refs = authored['sourceReadingComponentIds'] if 'sourceReadingComponentIds' in authored else [authored['readingSourceId']]
            refs = refs if isinstance(refs, list) and all(isinstance(ref, str) and ref for ref in refs) else []
            for ref in refs:
                matches = [ref] if ref in readings else aliases.get(ref, [])
                if len(matches) == 1:
                    linked.extend(matches)
                else:
                    missing.append(ref)
                    ambiguous = ambiguous or len(matches) > 1
        elif role == 'audiobook':
            parent = authored.get('parent_activity_id')
            if (isinstance(parent, str) and re.fullmatch(r'M01-W(?:0[1-9]|1[0-4])-P[0-9]{2}', parent)
                    and source_key(authored) in {f'{parent}-AUDIOBOOK', f'{parent}-AUDIOBOOK-COMPANION'}):
                candidates = [rid for rid in readings if metadata[rid].get('source_content_type') == 'point_reading'
                              and metadata[rid].get('parent_activity_id') == parent]
                if len(candidates) == 1 and source_key(metadata[candidates[0]]) == f'{parent}-READING':
                    linked = candidates
                else:
                    ambiguous = len(candidates) > 1
        result[cid] = {'readingIds': list(dict.fromkeys(linked)),
                       'status': 'ambiguous' if ambiguous else 'partial' if linked and missing else 'mapped' if linked else 'unmatched',
                       'unresolvedReferences': missing}
        # A Point destination is presentation navigation, never a reading link.
        # Require corroborating source references and narration asset ownership;
        # a Point number/title alone cannot move a recording into Reading Room.
        if not linked and not ambiguous and missing:
            parents = [re.fullmatch(r'(?:COMP-)?(M01-W(0[1-9]|1[0-4])-P([0-9]{2}))-EXTENDED-READING', ref)
                       for ref in missing]
            if all(parents) and len({match[1] for match in parents}) == 1:
                parent, source_week, point = parents[0].group(1, 2, 3)
                asset = authored.get('bookNarrationAssetId')
                if (type(authored.get('pointNumber')) is int and authored['pointNumber'] == int(point)
                        and isinstance(asset, str) and asset.startswith(f'PMP/M1W{source_week}P{point}/')
                        and authored.get('parent_activity_id') in (None, parent)):
                    destinations = [rid for rid in readings
                                    if metadata[rid].get('source_content_type') == 'point_reading'
                                    and metadata[rid].get('parent_activity_id') == parent
                                    and source_key(metadata[rid]) == f'{parent}-READING']
                    if len(destinations) == 1:
                        result[cid]['additionalPointReadingRoomIds'] = destinations
    return result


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


def studio_fields(settings, title, *, module_id=None):
    settings = presentation_object(settings)
    legacy = presentation_object(settings.get('legacySettings'), max_layers=2)
    authored = {**legacy, **{key: value for key, value in settings.items() if value is not None}}
    result = risk_studio_fields(module_id, settings)
    # Source parent refers to the imported teaching week, not its scheduled
    # slot or the physical IDs of a later copy. This is Studio presentation
    # metadata only; never replace canonical IDs, types or learning values.
    teaching_week = authored.get('teachingWeek')
    if (module_id in STAKEHOLDER_MODULES
            and type(teaching_week) is int and 1 <= teaching_week <= 14
            and authored.get('parent_activity_id') == f'M01-W{teaching_week:02d}'
            and authored.get('pointNumber') is None
            and isinstance(authored.get('source_content_type'), str)
            and authored.get('source_content_type') in WEEKLY_ROLES):
        result['weeklyRole'] = authored['source_content_type']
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
    extra_select = '''c.title, c.type, c.module_catalogue_id, c.week_id, jsonb_build_object(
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
    extra_settings = "'sourceMaterialKey',c.settings_json->'sourceMaterialKey','canonical_component_id',c.settings_json->'canonical_component_id','canonical_activity_id',c.settings_json->'canonical_activity_id','bookNarrationAssetId',c.settings_json->'bookNarrationAssetId','publicationBatch',c.settings_json->'publicationBatch','parent_activity_id',c.settings_json->'parent_activity_id','teachingWeek',c.settings_json->'teachingWeek','navigationOnly',c.settings_json->'navigationOnly','sourceSectionTitle',c.settings_json->'sourceSectionTitle','masterstudyMaterialId',c.settings_json->'masterstudyMaterialId'," if studio else ''
    if studio:
        extra_settings += "'readingSourceId',c.settings_json->'readingSourceId','studioWeekCover',c.settings_json->'studioWeekCover','sourceSectionId',c.settings_json->'sourceSectionId','masterstudySectionId',c.settings_json->'masterstudySectionId','masterstudyCourseId',c.settings_json->'masterstudyCourseId',"
        extra_settings += "'required',c.settings_json->'required','optional',c.settings_json->'optional','requirement',c.settings_json->'requirement','countsTowardsRequiredCompletion',c.settings_json->'countsTowardsRequiredCompletion',"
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
    relationships = studio_reading_relationships([row for row in rows if row['id'] in activity_ids], module_id, week_id) if studio else {}
    result = {}
    for row in rows:
        if row['id'] not in activity_ids:
            continue
        fields = presentation_fields(row['presentation'])
        if studio:
            fields.update(studio_fields(row['presentation'], row['title'], module_id=module_id))
            if str(row.get('type') or '').strip().lower() == 'quiz' and _optional_quiz(row['presentation']):
                fields.setdefault('studio', {})['optionalQuiz'] = True
            if row['id'] in relationships:
                fields['sourceReadingComponentIds'] = relationships[row['id']]['readingIds']
                if relationships[row['id']].get('additionalPointReadingRoomIds'):
                    fields['additionalPointReadingRoomIds'] = relationships[row['id']]['additionalPointReadingRoomIds']
            resources = presentation_object(row.get('poster_resources'))
            resources['legacySettings'] = presentation_object(row['presentation']).get('legacySettings')
            poster = (poster_fields(module_id, week_id, row['id'], fields, resources)
                      if module_id not in STAKEHOLDER_MODULES or fields.get('studio', {}).get('weeklyRole') == 'poster' else {})
            if poster:
                fields.setdefault('studio', {})['poster'] = poster
            cover = weekly_cover_fields(module_id, week_id, row['presentation'])
            if cover:
                fields.setdefault('studio', {})['weeklyCover'] = cover
        result[row['id']] = fields
    return result
