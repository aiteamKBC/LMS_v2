"""Canonical instructional discovery, separate from learner authorization."""
import json
from html.parser import HTMLParser
from pathlib import Path
from functools import lru_cache
from urllib.parse import unquote, urlsplit
from curriculum_api.week_visibility import visible_child_sql, visible_week_sql
from learner_api.module_placement_sql import current_module_sql
from .. import sources
from .text import canonical, digest
from .store import decoded


@lru_cache(maxsize=1)
def withheld():
    return frozenset(json.loads(Path(__file__).with_name('withheld_paths.json').read_text(encoding='utf-8')))


class Links(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.urls = []
        self.embedded = []
        self.feed(html or '')

    def handle_starttag(self, tag, attrs):
        if tag in ('iframe', 'embed', 'object', 'a'):
            value = dict(attrs).get('href' if tag == 'a' else 'data' if tag == 'object' else 'src')
            if value:
                self.urls.append(value)
                if tag != 'a':
                    self.embedded.append(value)


def storage_path(url):
    from learner_api.reading_document_identity import embedded_curriculum_pdf_path
    from curriculum_api.catalogue.infrastructure.upload_paths import COMPONENT_UPLOAD_ROOT
    pdf = embedded_curriculum_pdf_path(url)
    if pdf:
        return pdf
    relative = sources.upload_path(url)
    return f'{COMPONENT_UPLOAD_ROOT}/{relative}' if relative else None


def safe(row):
    settings = sources.normalized_settings(decoded(row.get('settings_json') or {}))
    return (row['type'] in sources.SAFE_TYPES and not sources.protected(row['title'], settings)
        and settings.get('navigationOnly') is not True
        and not (isinstance(settings.get('studio'), dict) and settings['studio'].get('navigationOnly') is True))


def component_sources(row):
    if not safe(row):
        return []
    settings = sources.normalized_settings(decoded(row['settings_json']))
    base = dict(module_id=row['module_id'], week_id=row['week_id'], component_id=row['id'],
                revision=bytes(row['revision']), members=[])
    result = []
    for field in ('description', *sources.TEXT_KEYS):
        value = row.get(field) if field == 'description' else settings.get(field)
        if isinstance(value, str) and value.strip():
            key = canonical([base['module_id'], base['week_id'], row['id'], field])
            result.append(dict(base, kind='field', field=field, key=key, value=value, resolver='inline'))
    links = Links('\n'.join(str(settings.get(k) or '') for k in sources.TEXT_KEYS))
    urls = links.urls + [settings[k] for k in sources.RESOURCE_KEYS if isinstance(settings.get(k), str)]
    metadata = settings.get('sourceFiles') or []
    if not isinstance(metadata, list) or any(not isinstance(item, dict) for item in metadata):
        return result
    files = settings.get('files') or []
    urls += [item.get('url', '') for item in metadata + (files if isinstance(files, list) else []) if isinstance(item, dict)]
    for path in sorted({p for url in urls if isinstance(url, str) and (p := storage_path(url))}):
        expected, rejected = set(), False
        for item in metadata:
            url = item.get('url') or ''
            if not isinstance(url, str):
                rejected = True
                continue
            name = unquote(urlsplit(url).path).rsplit('/', 1)[-1]
            if storage_path(url) == path or (name and (path.rsplit('/', 1)[-1] == name or path.endswith('-' + name))):
                rejected |= sources.protected(item.get('label'), {'weeklyRole': item.get('role')})
                if item.get('sha256') is not None:
                    expected.add(str(item['sha256']))
        result.append(dict(base, kind='file', field='file:' + digest(path).hex(), key=path,
            resolver='curriculum_upload', expected=sorted(expected), rejected=rejected,
            reading={'contentHtml': settings.get('readingContent', ''), 'resourceUrl': settings.get('resourceUrl'),
                     'notebookSourceFiles': metadata, 'files': files},
            embedded=path in {storage_path(url) for url in Links(settings.get('readingContent') or '').embedded}))
    return result


class Catalog:
    def __init__(self, store):
        self.store = store

    def components(self, module, week=None, component=None, skip=()):
        return self.store.rows(f'''SELECT c.id,c.module_catalogue_id AS module_id,c.week_id,c.type,c.title,
          c.description,c.settings_json,studio_knowledge.source_revision(c.module_catalogue_id,c.week_id,c.id) AS revision
          FROM curriculum.components c JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
          JOIN curriculum.modules m ON m.module_catalogue_id=c.module_catalogue_id
          WHERE m.module_catalogue_id=%s AND {visible_child_sql('c')} AND {visible_week_sql('w')} AND {current_module_sql('m')}
          AND c.type=ANY(%s) AND (%s::text IS NULL OR c.week_id=%s) AND (%s::text IS NULL OR c.id=%s)
          AND NOT(c.id=ANY(%s)) ORDER BY c.id''', [module, list(sources.SAFE_TYPES), week, week, component, component,list(skip)])

    def weeks(self, module, week=None):
        return self.store.rows(f'''SELECT w.id,w.module_catalogue_id AS module_id,w.summary,w.learning_outcomes,
          p.points_json,studio_knowledge.source_revision(w.module_catalogue_id,w.id,NULL) AS revision
          FROM curriculum.weeks w JOIN curriculum.modules m ON m.module_catalogue_id=w.module_catalogue_id
          LEFT JOIN curriculum.web_week_points p ON p.module_id=w.module_catalogue_id AND p.week_id=w.id
          WHERE m.module_catalogue_id=%s AND {visible_week_sql('w')} AND {current_module_sql('m')}
          AND (%s::text IS NULL OR w.id=%s) ORDER BY w.id''', [module, week, week])

    def discover(self, module, week=None, component=None, skip=()):
        rows = self.components(module, week, component, skip)
        result = [source for row in rows for source in component_sources(row)]
        if component is not None:
            return result
        for row in self.weeks(module, week):
            base = dict(module_id=module, week_id=row['id'], component_id=None,
                        revision=bytes(row['revision']), resolver='inline', members=[])
            outcomes = decoded(row['learning_outcomes']) if isinstance(row['learning_outcomes'], str) else row['learning_outcomes']
            if isinstance(outcomes, list):
                outcomes = '\n'.join(v if isinstance(v, str) else str(v.get('text') or v.get('description') or v.get('title') or '') for v in outcomes)
            for kind, field, value in [('weekly_introduction','summary',row['summary']), ('learning_outcomes','learning_outcomes',outcomes)]:
                if isinstance(value, str) and value.strip():
                    result.append(dict(base, kind=kind, field=field, key=canonical([module,row['id'],None,field]), value=value))
            points = decoded(row['points_json']) if row['points_json'] else []
            # Points require current member identity even when unchanged bodies
            # were omitted by the incremental scanner.
            allowed = {c['id'] for c in rows if c['week_id'] == row['id'] and safe(c)}
            if skip:
                allowed.update(r['id'] for r in self.store.rows('SELECT id FROM curriculum.components WHERE id=ANY(%s) AND week_id=%s AND module_catalogue_id=%s',[list(skip),row['id'],module]))
            for point in points:
                members = sorted(allowed.intersection(point.get('componentIds') or []))
                if members and not sources.protected(point.get('title'), {}):
                    field = 'point:' + point['id']
                    result.append(dict(base, kind='point', field=field, key=canonical([module,row['id'],None,field]),
                                       value=point['title'], members=members))
        return result

    def scan(self, module, namespace):
        """Transfer bodies only for changed/new components; hashes remain canonical."""
        cached = self.store.rows(f'''SELECT s.*,d.canonical_key,d.resolver_kind FROM studio_knowledge.source_associations s
          JOIN studio_knowledge.documents d ON d.id=s.document_id
          JOIN curriculum.components c ON c.id=s.component_id AND c.week_id=s.week_id AND c.module_catalogue_id=s.module_id
          JOIN curriculum.weeks w ON w.id=s.week_id AND w.module_catalogue_id=s.module_id
          JOIN curriculum.modules m ON m.module_catalogue_id=s.module_id
          WHERE s.module_id=%s AND d.environment_namespace=%s AND {visible_child_sql('c')} AND {visible_week_sql('w')} AND {current_module_sql('m')}
          AND s.state IN ('stale','current') AND s.canonical_revision_sha256=studio_knowledge.source_revision(s.module_id,s.week_id,s.component_id)
          AND NOT EXISTS(SELECT 1 FROM studio_knowledge.source_associations other JOIN studio_knowledge.documents od ON od.id=other.document_id
            WHERE other.component_id=s.component_id AND other.module_id=s.module_id AND od.environment_namespace=d.environment_namespace
            AND (other.state IN ('withdrawn','quarantined') OR other.canonical_revision_sha256<>s.canonical_revision_sha256))''', [module,namespace])
        unchanged = [dict(module_id=r['module_id'],week_id=r['week_id'],component_id=r['component_id'],
            kind=r['source_kind'],field=r['field_locator'],key=r['canonical_key'],resolver=r['resolver_kind'],
            revision=bytes(r['canonical_revision_sha256']),members=r['member_component_ids']) for r in cached]
        return unchanged + self.discover(module,skip={r['component_id'] for r in cached})

    def lookup(self, association):
        return next((s for s in self.discover(association['module_id'], association['week_id'], association['component_id'])
                     if s['field'] == association['field_locator'] and s['key'] == association['canonical_key']), None)
