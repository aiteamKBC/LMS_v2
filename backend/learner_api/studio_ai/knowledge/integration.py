"""Opt-in adapter retaining the existing tool and citation contracts."""
import time
import re
import logging
from concurrent.futures import ThreadPoolExecutor
from . import config
from .extraction import NativeFiles
from .provider import OpenAIEmbeddings, validate_vectors
from .store import Store, decoded
from .search import authorized_cte, retrieve, scope_params
from .text import INPUT_RECIPE, digest
from .. import sources
from ..navigation import destination

logger = logging.getLogger(__name__)


def requests_book_chapter(question):
    return bool(re.search(r'\bbook\s+chapter\b|\b(?:full|textbook)\s+chapter\b|\bchapter\s+(?:text|content|reading)\b', question, re.I))


def chapter_components(activities):
    # Authored role and reading type distinguish a book from a podcast whose
    # title happens to say "Narrated Section of the Book".
    return {cid for cid, activity in activities.items() if activity['type'] == 'reading'
        and 'chapter_reading' in (activity.get('weeklyRole'), activity.get('sourceContentType'))}


def make_retriever(tools, legacy):
    mode = config.option('STUDIO_KNOWLEDGE_MODE', 'legacy')
    if mode == 'legacy':
        return legacy(tools)
    retriever = HybridRetriever(tools)
    retriever.configuration_error = None if mode=='hybrid' else 'invalid_studio_knowledge_mode'
    return retriever


def named_case_activities(question, activities):
    """An unambiguous named case is a source constraint, not a related reading.

    Use only exact distinctive title phrases already in the authorized context.
    Comparisons and ambiguous names retain the wider authorized search.
    """
    if not re.search(r'\bcase\b', question, re.I) or re.search(
            r'\b(compare|comparison|contrast|versus|across|both|difference)\b', question, re.I):
        return activities
    words = lambda value: ' '.join(re.findall(r'[a-z0-9]+', value.casefold()))
    query = ' ' + words(question) + ' '
    matches = {}
    for cid, activity in activities.items():
        title = re.sub(r'^\s*reading\s*[-:\u00b7–—]\s*', '', activity['title'], flags=re.I)
        title = re.sub(r'^\s*(?:week|chapter)\s*\d+\s*[-:–—]?\s*', '', title, flags=re.I)
        title = words(title)
        if len(title.split()) >= 3 and ' ' + title + ' ' in query:
            matches[cid] = activity
    return matches if len(matches) == 1 else activities


def identity_stamps(files, paths):
    """Parallel independent read-only identity probes; no cross-request cache."""
    paths=list(dict.fromkeys(paths))
    def read(path):
        try:return files.stamp({'key':path})
        except Exception:return None
    if not paths:return {}
    with ThreadPoolExecutor(max_workers=min(8,len(paths))) as pool:
        return dict(zip(paths,pool.map(read,paths)))


class HybridRetriever:
    def __init__(self, tools, store=None, files=None, provider_factory=OpenAIEmbeddings):
        self.tools, self.store = tools, store or Store()
        self.files = files or NativeFiles()
        self.provider_factory = (lambda profile: OpenAIEmbeddings(profile,
            client=getattr(tools,'query_client',None),compact=True)) if provider_factory is OpenAIEmbeddings else provider_factory
        self.citations, self.query_vectors = {}, {}
        self.calls, self.elapsed = 0, 0
        self.configuration_error = None

    @staticmethod
    def empty(status, reason):
        return {'sources': [], 'retrieval': {'attempted': False, 'status': status}, 'limitations': [reason]}

    def search(self, query, point_id='', component_id=''):
        from ..context import authorize
        from learner_api import canonical_learning
        authorize(self.tools.account, self.tools.kind, self.tools.pk)
        if self.configuration_error:
            return self.empty('unavailable', self.configuration_error)
        owner = canonical_learning.require_profile(self.tools.pk)
        if owner['learner_type'] != self.tools.kind:
            return self.empty('invalid_scope', 'learner_type_mismatch')
        self.calls += 1
        if self.calls > 2:
            return self.empty('limited', 'retrieval_call_limit')
        started = time.monotonic()
        try:
            return self._search(owner['id'], query, point_id, component_id, started)
        except Exception as error:
            logger.warning('Studio Hybrid retrieval failed type=%s', type(error).__name__)
            # No fallback to parsing documents on a hybrid request. The explicit
            # legacy mode is the operator-controlled rollout/rollback fallback.
            return self.empty('unavailable', 'persistent_index_unavailable')
        finally:
            self.elapsed += time.monotonic() - started

    def _search(self, owner, question, point_id, component_id, started):
        context = self.tools.context
        point = next((p for p in context['learningPoints'] if p['id']==point_id), None) if point_id else None
        if point_id and not point:
            return self.empty('invalid_scope', 'unassigned_point')
        if point_id and not self.point_current(point):
            return self.empty('invalid_scope','point_configuration_changed')
        activities = {a['id']:a for a in context['activities'] if a['available'] and not a['isQuiz']
            and a['type'] in sources.SAFE_TYPES and not sources.protected(a['title'], a)
            and (not point or a['id'] in point['componentIds']) and (not component_id or a['id']==component_id)}
        if component_id and not activities:
            return self.empty('invalid_scope', 'unassigned_or_protected_component')
        case_scoped = False
        if not point_id and not component_id:
            narrowed = named_case_activities(question, activities)
            case_scoped = narrowed is not activities
            activities = narrowed
        params = scope_params(owner, config.namespace(), context, list(activities), not point_id and not component_id and not case_scoped)
        profile_id = config.option('STUDIO_KNOWLEDGE_QUERY_PROFILE')
        book_request = requests_book_chapter(question)
        book_components = chapter_components(activities) if book_request else set()
        authorized = self.store.rows(authorized_cte() + ''' SELECT a.id,component_id,resolver_kind,canonical_key,field_locator,
            storage_stamp,extraction_coverage,to_jsonb(p) AS query_profile FROM authorized a
            LEFT JOIN studio_knowledge.embedding_profiles p ON p.id=%s::uuid AND p.state='active' ''', params + [profile_id or None])
        if not authorized:
            return self.empty('partial', 'no_current_approved_index')
        approved, gaps = [], []
        paths=list(dict.fromkeys(s['canonical_key'] for s in authorized if s['resolver_kind']=='curriculum_upload'))
        deferred=context.get('_teachingOnly') is True
        stamps={} if deferred else identity_stamps(self.files,paths[:24])
        if set(activities) - {source['component_id'] for source in authorized}:
            gaps.append('some_assigned_sources_not_indexed_or_approved')
        for source in authorized:
            if book_request and source['resolver_kind'] != 'curriculum_upload' and source.get('field_locator') not in ('readingContent', 'lessonContent', 'transcript'):
                # Descriptions/overview metadata are not the requested chapter
                # or case text, even when their titles match every query term.
                continue
            if any(value for key,value in (decoded(source['extraction_coverage']) or {}).items() if key not in ('text','blank')):
                gaps.append('resource_extraction_incomplete')
            if source['resolver_kind'] == 'curriculum_upload':
                path = source['canonical_key']
                if deferred and path in paths[:24]:
                    approved.append(source['id'])
                    continue
                if path not in stamps:
                    gaps.append('storage_identity_check_limit')
                    continue
                if not stamps[path] or stamps[path] != source['storage_stamp']:
                    gaps.append('stale_or_unavailable_document')
                    continue
            approved.append(source['id'])
        if not approved:
            return self.empty('partial', 'no_verified_current_index')
        embedding_profile, vector = None, None
        embedding_ms = 0
        overview = bool(point_id or component_id) and bool(re.search(r'\b(summary|summari[sz]e|overview)\b',question,re.I))
        transcript = bool(component_id and re.search(r'\btranscript\b',question,re.I))
        if profile_id and not overview:
            embedding_profile = decoded(authorized[0]['query_profile'])
            if embedding_profile and embedding_profile['input_recipe_sha256'] == '\\x' + INPUT_RECIPE.hex():
                key = (str(profile_id), question)
                try:
                    if key not in self.query_vectors:
                        provider = self.provider_factory(embedding_profile)
                        if (provider.provider,provider.model,provider.dims,provider.revision) != tuple(embedding_profile[k] for k in ('provider','model','dimensions','model_revision')):
                            raise ValueError('embedding_profile_mismatch')
                        embedding_started = time.monotonic()
                        try:
                            vectors, _ = provider.embed([question])
                        finally:
                            embedding_ms = (time.monotonic() - embedding_started) * 1000
                        self.query_vectors[key] = validate_vectors(vectors,1,embedding_profile['dimensions'])[0]
                    vector = self.query_vectors[key]
                except Exception:
                    gaps.append('query_embedding_unavailable_lexical_only')
            else:
                gaps.append('embedding_profile_unavailable_lexical_only')
        elif not overview:
            gaps.append('semantic_search_disabled_lexical_only')
        # No document is sent to a provider until its current storage identity
        # has passed. Ranking cached vectors/text first avoids probing unrelated
        # files; stale winners are excluded and exact ranking is repeated.
        while approved:
            rows, limits = retrieve(self.store, params, approved, question, embedding_profile, vector,
                overview=overview,transcript=transcript,deduplicate_sources=True,
                result_limit=8 if deferred else None)
            gaps += limits
            if book_request:
                chapter_rows = [r for r in rows if r['component_id'] in book_components]
                chapter_sources = [s['id'] for s in authorized
                    if s['id'] in approved and s['component_id'] in book_components]
                if not chapter_rows and chapter_sources:
                    # A title-heavy or semantic lane may have crowded the book
                    # out of the bounded hit list. Reuse the query vector and
                    # recheck the same authorization SQL; no extra provider call.
                    chapter_rows, chapter_limits = retrieve(self.store, params, chapter_sources,
                        question, embedding_profile, vector, deduplicate_sources=True, result_limit=4)
                    gaps += chapter_limits
                if chapter_rows:
                    preferred = chapter_rows[0]
                    rows = [preferred] + [r for r in rows if r is not preferred]
            used={row['source_id'] for row in rows}
            checked=identity_stamps(self.files,[s['canonical_key'] for s in authorized
                if s['id'] in used and s['resolver_kind']=='curriculum_upload'])
            invalid={s['id'] for s in authorized if s['id'] in used and s['resolver_kind']=='curriculum_upload'
                and checked.get(s['canonical_key'])!=s['storage_stamp']}
            if invalid:gaps.append('document_changed_during_search')
            if not deferred or not invalid:break
            approved=[sid for sid in approved if sid not in invalid]
        current={row['source_id'] for row in rows}-invalid
        if point_id and not self.point_current(point):
            return self.empty('invalid_scope','point_configuration_changed')
        result, seen, components = [], set(), set()
        diverse, extra = [], []
        for row in rows:
            if row['component_id'] in components:
                extra.append(row)
            else:
                diverse.append(row)
                components.add(row['component_id'])
        for row in diverse + extra:
            if row['source_id'] not in current:
                continue
            component = row['component_id']
            reference = (f"PDF page {row['page_start']}" if row['locator_kind']=='pdf_page' else
                f"Slide {row['page_start']}" if row['locator_kind']=='slide' else
                {'description':'Description','readingContent':'Reading','lessonContent':'Lesson','transcript':'Transcript',
                 'summary':'Introduction','learning_outcomes':'Learning outcomes'}.get(row['section_path'],row['section_path']))
            if row['locator_kind'] != 'field' and len({s['canonical_key'] for s in authorized
                    if s['component_id']==component and s['resolver_kind']=='curriculum_upload'}) > 1:
                # Several files can have the same physical page number. Keep the
                # existing reference/action contract but disambiguate the file.
                path = row['canonical_key']
                reference += f" — {path.rsplit('/',1)[-1][:100]} [{digest(path).hex()[:8]}]"
            identity = (component,reference)
            if identity in seen:
                continue
            seen.add(identity)
            action = destination(context, 'activity', component) if component else destination(context, 'week', context['weekId'])
            if not action:
                continue
            memberships = [p for p in context['learningPoints'] if component in p['componentIds']]
            membership = memberships[0] if len(memberships)==1 else None
            source = dict(title=activities[component]['title'] if component else context['weekTitle'],
                pointId=membership['id'] if membership else None, pointTitle=membership['title'] if membership else None,
                pointNumber=membership.get('number') if membership else None, reference=reference,
                moduleId=context['moduleId'],weekId=context['weekId'],physicalWeekId=context.get('_physicalWeekId'),componentId=component,action=action)
            source_id = next((key for key,value in self.citations.items() if value==source), None) or f'S{len(self.citations)+1}'
            self.citations[source_id] = source
            result.append(dict(id=source_id, **source, excerpt=row['text'],
                contextComplete=row.get('context_complete', False)))
            if len(result)==4:
                break
        if not result:
            gaps.append('no_matching_authorized_text')
        if book_request and not any(s['componentId'] in book_components for s in result):
            gaps.append('requested_book_chapter_no_verified_excerpt')
        logger.info('Studio Hybrid retrieval persisted_vector=%s profile=%s dimensions=%s sources=%s query_embedding_ms=%.2f limitations=%s',
            vector is not None, str(profile_id or ''), embedding_profile.get('dimensions') if embedding_profile else None,
            len(result), embedding_ms, sorted(set(gaps)))
        return {'sources':result,'retrieval':{'attempted':True,'status':'partial' if gaps else 'searched'},
            'limitations':sorted(set(gaps)), 'retrievalMs':round((time.monotonic()-started)*1000,2),
            'queryEmbeddingMs':round(embedding_ms,2)}

    def point_current(self, point):
        context = self.tools.context
        saved = self.store.one('SELECT points_json FROM curriculum.web_week_points WHERE module_id=%s AND week_id=%s',
            [context['moduleId'],context.get('_physicalWeekId')])
        if not saved:
            return False
        # The request context projects authored groups onto assigned activities.
        # Reuse that canonical projection: unassigned authored members must not
        # invalidate a legitimate partial assignment. Retrieval SQL independently
        # rechecks current assignment, availability and approved source revisions.
        from learner_api.web_week_points import project_points
        week = context.get('_physicalWeekId')
        projected = project_points(
            [(a['id'], week, context['moduleId']) for a in context['activities']],
            {week: {'moduleId': context['moduleId'], 'points': decoded(saved['points_json'])}})
        current = next((p for p in projected.get('weeks', {}).get(week, {}).get('points', [])
            if p['id'] == point['id']), None)
        return bool(current and set(current['componentIds']) == set(point['componentIds']))
