"""Versioned author materials only. Never index learner answers, names or meetings."""
from collections import Counter
import re

from azure.core.exceptions import AzureError
from botocore.exceptions import BotoCoreError, ClientError
from learner_api.assignment_topics import topics_from_settings
from . import hub_assignments
from .hub_assignments import BRIEF, SOLUTION, decoded, plain, resource_path
from .hub_sources import digest, lms
from .hub_retrieval import chunks, rank
from .hub_embeddings import similarities
from .hub_files import content_stamp
from .models import HubMaterial


FIELDS = {
    'reading': ('readingContent', 'mainLearningOutcomes', 'keyPoints'),
    'video': ('learningBrief', 'lessonContent', 'lessonMaterialsNotes', 'postWatchTask'),
    'powerpoint': ('speakerNotes',),
    'podcast': ('listeningFocus', 'transcript'),
    'live_session': ('sessionPurpose', 'preparationInstructions', 'reflectionQuestions'),
}
# Never select the whole settings object for lessons. It can contain meeting
# links, participant lists, upload credentials and unrelated authoring fields.
LESSON_KEYS = sorted({key for fields in FIELDS.values() for key in fields} | {'shortDescription'} |
                     {'readingSource', 'uploadedFileUrl', 'presentationUrl', 'resourceUrl'})
LESSON_JSON = 'jsonb_strip_nulls(jsonb_build_object(' + ','.join(
    f"'{key}',cfg->'{key}'" for key in LESSON_KEYS) + '))'
# Use the very same version key for the database build and as-of meeting lookup.
# Only author text fields for the selected lesson type can enter the library.
TEXT_ARRAY = 'CASE type ' + ' '.join(
    f"WHEN '{kind}' THEN jsonb_build_array(" +
    ','.join(f"CASE WHEN jsonb_typeof(cfg->'{k}')='string' THEN cfg->>'{k}' END" for k in fields)
    + ')' for kind, fields in FIELDS.items()) + ' END'
LESSON_KEY = """encode(sha256(convert_to(jsonb_build_array(
    'lesson-v2',programme,module,week,component,type,author_text)::text,'UTF8')), 'hex')"""

CATALOGUE = """
SELECT m.programme_id AS programme, c.module_catalogue_id AS module, c.week_id AS week,
       c.id AS component, c.type, c.settings_json AS cfg, c.ksb_mappings AS mappings,
       w.learning_outcomes AS outcomes, c.copied_from_id
FROM curriculum.modules m JOIN curriculum.components c USING (module_catalogue_id)
JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
WHERE NOT m.is_programme_deleted AND m.deleted_at IS NULL AND m.programme_id<>''
 AND NOT w.is_programme_deleted AND w.deleted_at IS NULL
 AND NOT c.is_programme_deleted AND c.deleted_at IS NULL
"""
# A changed lesson must have a matching revision from before the appointment.
LESSONS = """
WITH sources AS (
 SELECT m.programme_id AS programme, c.module_catalogue_id AS module, c.week_id AS week,
        c.id AS component, c.type, c.display_order,
        CASE WHEN c.updated_at<=scope.cutoff THEN jsonb_build_object(
            'settings_json', c.settings_json, 'ksb_mappings', c.ksb_mappings,
            'title', c.title, 'description', c.description)
             WHEN rev.snapshot->>'module_catalogue_id'=c.module_catalogue_id
              AND rev.snapshot->>'week_id'=c.week_id AND rev.snapshot->>'type'=c.type
              AND rev.snapshot->>'deleted_at' IS NULL
              AND coalesce(rev.snapshot->>'is_programme_deleted','false')='false'
             THEN rev.snapshot END AS revision
 FROM curriculum.modules m JOIN curriculum.components c USING (module_catalogue_id)
 JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
 CROSS JOIN (SELECT %s::timestamptz AS cutoff) scope
 LEFT JOIN LATERAL (
    SELECT snapshot FROM curriculum.record_revisions
    WHERE entity_type='component' AND entity_id=c.id AND created_at<=scope.cutoff
    ORDER BY revision_no DESC LIMIT 1
 ) rev ON c.updated_at>scope.cutoff
 WHERE m.programme_id=%s AND c.module_catalogue_id=%s AND c.week_id=%s
 AND NOT m.is_programme_deleted AND m.deleted_at IS NULL
 AND NOT w.is_programme_deleted AND w.deleted_at IS NULL AND w.created_at<=scope.cutoff
 AND NOT c.is_programme_deleted AND c.deleted_at IS NULL AND c.created_at<=scope.cutoff
 AND c.type=ANY(%s)
), scoped AS (
 SELECT *, revision->'settings_json' AS cfg FROM sources WHERE revision IS NOT NULL
)
SELECT programme,module,week,component,type,""" + LESSON_JSON + """ AS config,
       revision->'ksb_mappings' AS mappings, revision->>'title' AS title,
       revision->>'description' AS description,
       """ + LESSON_KEY + """ AS lesson_key
FROM (SELECT *, """ + TEXT_ARRAY + """ AS author_text FROM scoped) versions
ORDER BY display_order,component
"""


def catalogue_scope(programme, module):
    conditions, args = [], []
    for column, value in [('m.programme_id', programme), ('c.module_catalogue_id', module)]:
        if value:
            conditions.append(' AND ' + column + '=%s')
            args.append(value)
    return CATALOGUE + ''.join(conditions), args


def catalogue(programme=None, module=None, *, uploads_only=False):
    query, args = catalogue_scope(programme, module)
    yield lms("SELECT programme,module,week,component,type,cfg AS config,mappings,outcomes,copied_from_id FROM (" +
              query + " AND c.type='assignment' ORDER BY c.id) assignments", args)
    last = ''
    while True:
        projection = ("jsonb_build_object('readingSource',cfg->'readingSource',"
                      "'uploadedFileUrl',cfg->'uploadedFileUrl','resourceUrl',cfg->'resourceUrl',"
                      "'presentationUrl',cfg->'presentationUrl')" if uploads_only else LESSON_JSON)
        version = 'NULL' if uploads_only else LESSON_KEY
        page = lms("""
            SELECT programme,module,week,component,type,""" + projection + """ AS config,
                   """ + version + """ AS lesson_key
            FROM (SELECT *, """ + TEXT_ARRAY + """ AS author_text FROM (""" + query + """
              AND c.type=ANY(%s) AND c.id>%s ORDER BY c.id LIMIT 500
            ) page) versions ORDER BY component""", [*args, ['powerpoint', 'reading'] if uploads_only else list(FIELDS), last])
        if not page:
            return
        yield page
        last = page[-1]['component']


def index_lessons(programme=None, module=None):
    """Keep large lesson texts in Postgres, with short, repeatable insert batches."""
    query, args = catalogue_scope(programme, module)
    sql = """
    WITH page AS MATERIALIZED (
        SELECT programme,module,week,component,type,""" + TEXT_ARRAY + """ AS author_text
        FROM (""" + query + """ AND c.type=ANY(%s) AND c.id>%s ORDER BY c.id LIMIT 1500) scoped
    ), versions AS MATERIALIZED (
        SELECT *, """ + LESSON_KEY + """ AS fingerprint FROM page
        WHERE EXISTS (SELECT FROM jsonb_array_elements_text(author_text) t(value)
                      WHERE btrim(value)<>'')
    ), added AS (
        INSERT INTO qms_hub_material
            (fingerprint, programme, module, week, component, topic, kind, content, created_at)
        SELECT fingerprint,programme,module,week,component,'',type,
               jsonb_build_object('authorText',author_text),CURRENT_TIMESTAMP
        FROM versions ON CONFLICT (fingerprint) DO NOTHING RETURNING 1
    )
    SELECT max(component) AS last_id, (SELECT count(*) FROM added) AS added,
           (SELECT count(*) FROM versions) AS available FROM page
    """
    last = ''
    counts = Counter()
    while True:
        batch = lms(sql, [*args, list(FIELDS), last])[0]
        if batch['last_id'] is None:
            return counts
        counts['indexed'] += batch['added']
        counts['reused'] += batch['available'] - batch['added']
        last = batch['last_id']


def copied_resources(record, topic):
    """Trust a direct copy only when its original still proves the exact same resource."""
    original_id = record.get('copied_from_id')
    if not original_id or original_id == record['component']:
        return {}
    query, args = catalogue_scope(record['programme'], None)
    query += " AND c.type='assignment' AND c.id=%s"
    args.append(original_id)
    if record.get('cutoff'):
        # No newer template can prove the historic assignment's file.
        query += ' AND c.updated_at<=%s'
        args.append(record['cutoff'])
    rows = lms('SELECT module, component, cfg AS config FROM (' + query + ') origin', args)
    if len(rows) != 1:
        return {}
    original = rows[0]
    return {(r['url'], r.get('fileName')): resource_path(original, r)
            for t in topics_from_settings(decoded(original['config'], dict)) if t['id'] == topic['id']
            for r in t['resources'] if isinstance(r.get('url'), str) and isinstance(r.get('fileName'), str)}


def author_sources(record, topic=None, *, read_files=False):
    """Allowlist only curriculum fields, even when called with a submission row."""
    cfg = decoded(record['config'], dict)
    fields, files = [], []
    if topic is not None:
        fields.extend([('brief', topic['question']), ('instructions', topic['instructions']),
                       ('rubric', cfg.get('markingRubric'))])
        fields.extend(('learningOutcome', value) for value in decoded(record['outcomes'], list))
        codes = [k.get('ksb_code') for k in decoded(record.get('mappings'), list) if isinstance(k, dict)]
        for code in codes:
            if isinstance(code, str) and re.fullmatch(r'[KSB]\d+(?:\.\d+)?', code.strip(), re.I):
                fields.append(('mappedKsb', code.strip().upper()))
        copies = None
        for resource in topic['resources']:
            label = re.sub(r'[_\W]+', ' ', str(resource.get('fileName', '')))
            kind = 'modelSolution' if SOLUTION.search(label) else 'brief' if BRIEF.search(label) else None
            url = resource.get('url')
            if not kind and isinstance(url, str) and url.startswith(hub_assignments.UPLOAD):
                kind = 'assignmentResource'
            if kind:
                path = resource_path(record, resource)
                if (not path and read_files and isinstance(url, str) and url.startswith(hub_assignments.UPLOAD)
                        and isinstance(resource.get('fileName'), str)):
                    if copies is None:
                        copies = copied_resources(record, topic)
                    path = copies.get((url, resource['fileName']))
                files.append((kind, path))
    else:
        kind = record['type']
        fields.extend((kind, cfg.get(key)) for key in FIELDS[kind])
        if kind == 'powerpoint' or (kind == 'reading' and cfg.get('readingSource') in ('File', 'LMS resource')):
            url = cfg.get('uploadedFileUrl') or cfg.get('presentationUrl' if kind == 'powerpoint' else 'resourceUrl')
            if isinstance(url, str) and url.startswith(hub_assignments.UPLOAD):
                files.append((kind, resource_path(record, {'url': url})))
    return [(kind, text) for kind, text in fields if isinstance(text, str) and text.strip()], files


class Library:
    """Batch lookup by exact scope and source version. No 'latest' fallback."""

    def __init__(self, *, write=False, read_files=False):
        self.write = write
        self.read_files = read_files
        self.counts = Counter()

    def _storage_error(self, exc):
        code = exc.response.get('Error', {}).get('Code') if isinstance(exc, ClientError) else None
        if code in ('404', 'NoSuchKey', 'NotFound'):
            self.counts['object_missing'] += 1
        elif code in ('AccessDenied', '403', 'ExpiredToken', 'InvalidAccessKeyId'):
            self.counts['access_denied'] += 1
        elif code in ('412', 'PreconditionFailed'):
            self.counts['version_changed'] += 1
        else:
            self.counts['read_failed'] += 1

    def load(self, entries, *, with_components=False):
        pending = {}
        initial_keys = {}
        missing = []
        for rec, topic in entries:
            scope = {key: rec[key] for key in ('programme', 'module', 'week', 'component')}
            scope['topic'] = topic['id'] if topic else ''
            fields, files = author_sources(rec, topic, read_files=self.read_files)
            if fields:
                kind = 'assignment' if topic else rec['type']
                initial = digest(['inline-v1', scope, kind, fields])
                key = initial if topic else rec.get('lesson_key') or initial
                if key != initial:
                    # The first batches used the Python key. Reuse one only
                    # when every selected field and the entire scope match.
                    initial_keys[key] = initial
                pending[key] = (scope, kind, fields, None, None)
            for kind, path in files:
                stamp = None
                if path and self.read_files:
                    try:
                        stamp = content_stamp(path)
                    except (AzureError, OSError, ValueError, ClientError, BotoCoreError) as exc:
                        self._storage_error(exc)
                elif not path:
                    self.counts['unverified_link'] += 1
                if not stamp:
                    self.counts['unavailable' if self.read_files or not path else 'unchecked'] += 1
                    missing.append(kind)
                    continue
                key = digest(['file-v1', scope, kind, path, stamp])
                pending[key] = (scope, kind, None, path, stamp)

        saved = HubMaterial.objects.in_bulk([*pending, *initial_keys.values()]) if pending else {}
        result, additions = [], []
        for key, (scope, kind, fields, path, stamp) in pending.items():
            def append(content):
                if with_components:
                    result.extend(dict(item, component=scope['component']) for item in content)
                else:
                    result.extend(content)

            version = saved.get(key) or saved.get(initial_keys.get(key))
            if version:
                self.counts['reused'] += 1
                cached = version.content
                if isinstance(cached, dict):
                    # Authored rich text stays server-side. Use the same sanitiser
                    # for bulk-indexed lessons and on-demand historical versions.
                    for raw in cached['authorText']:
                        value = plain(raw)
                        if value:
                            append([dict(kind=kind, text=value)])
                else:
                    append(cached)
                continue
            if path:
                try:
                    text = hub_assignments.document_text({}, path, stamp=stamp)
                    if text and content_stamp(path) != stamp:
                        self.counts['version_changed'] += 1
                        text = ''
                except (AzureError, OSError, ValueError, ClientError, BotoCoreError) as exc:
                    self._storage_error(exc)
                    text = ''
                if not text or (kind == 'modelSolution' and not SOLUTION.search(text[:2000])):
                    self.counts['unavailable'] += 1
                    missing.append(kind)
                    continue
                fields = [(kind, text)]
            content = []
            for label, raw in fields:
                value = raw if path else plain(raw)
                if value:
                    content.append(dict(kind=label, text=value))
            if content:
                additions.append(HubMaterial(fingerprint=key, kind=kind, content=content, **scope))
                append(content)
        if additions and self.write:
            HubMaterial.objects.bulk_create(additions, ignore_conflicts=True, batch_size=100)
        self.counts['indexed' if self.write else 'new'] += len(additions)
        return result, missing


def build_library(library, programme=None, module=None):
    programmes, modules = set(), set()
    if library.write:
        library.counts.update(index_lessons(programme, module))
        query, args = catalogue_scope(programme, module)
        for row in lms('SELECT DISTINCT programme,module FROM (' + query +
                       ' AND c.type=ANY(%s)) scope', [*args, list(FIELDS)]):
            programmes.add(row['programme'])
            modules.add(row['module'])
    for page in catalogue(programme, module, uploads_only=library.write):
        entries = []
        for rec in page:
            programmes.add(rec['programme'])
            modules.add(rec['module'])
            if rec['type'] == 'assignment':
                for topic in topics_from_settings(decoded(rec['config'], dict)):
                    entries.append((rec, topic))
            else:
                entries.append((rec, None))
        library.load(entries)
    return dict(programmes=len(programmes), modules=len(modules), **library.counts)


def teaching_context(library, record, cutoff, materials, *, catalogue=(), transcript=''):
    """Use short, relevant excerpts from the assigned week, never other topics."""
    rows = lms(LESSONS, [cutoff, record['programme'], record['module'], record['week'], list(FIELDS)])
    scoped = {r['component']: r for r in rows if r['type'] in FIELDS and
              all(r[k] == record[k] for k in ('programme', 'module', 'week'))}
    lessons, missing = library.load(((row, None) for row in scoped.values()), with_components=True)
    populated = {item['component'] for item in lessons}
    for component, row in scoped.items():
        if component not in populated:
            outline = ' '.join(filter(None, (plain(row.get('title')), plain(row.get('description')),
                               plain(decoded(row['config'], dict).get('shortDescription')))))
            if outline:
                lessons.append(dict(component=component, kind='lessonOutline', text=outline))
    passages = []
    for item in lessons:
        row = scoped[item['component']]
        codes = {str(k.get('ksb_code', '')).strip().upper()
                 for k in decoded(row.get('mappings'), list) if isinstance(k, dict)}
        for text in chunks(item['text']):
            source = digest([row[k] for k in ('programme','module','week','component','type')]
                            + [item['kind'], text])
            passages.append(dict(kind=item['kind'], component=item['component'], text=text,
                                 codes=codes, source=source))
    return rank(passages, materials, catalogue, transcript, semantic=similarities), missing
