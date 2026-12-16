"""Opt-in adapter retaining the existing tool and citation contracts."""
import time
import re
from . import config
from .extraction import NativeFiles
from .provider import OpenAIEmbeddings, validate_vectors
from .store import Store, decoded
from .search import authorized_cte, retrieve, scope_params
from .text import INPUT_RECIPE, digest
from .. import sources
from ..navigation import destination


def make_retriever(tools, legacy):
    mode = config.option('STUDIO_KNOWLEDGE_MODE', 'legacy')
    if mode == 'legacy':
        return legacy(tools)
    retriever = HybridRetriever(tools)
    retriever.configuration_error = None if mode=='hybrid' else 'invalid_studio_knowledge_mode'
    return retriever


class HybridRetriever:
    def __init__(self, tools, store=None, files=None, provider_factory=OpenAIEmbeddings):
        self.tools, self.store = tools, store or Store()
        self.files, self.provider_factory = files or NativeFiles(), provider_factory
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
        except Exception:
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
        params = scope_params(owner, config.namespace(), context, list(activities), not point_id and not component_id)
        authorized = self.store.rows(authorized_cte() + ' SELECT id,component_id,resolver_kind,canonical_key,storage_stamp,extraction_coverage FROM authorized', params)
        if not authorized:
            return self.empty('partial', 'no_current_approved_index')
        approved, stamps, gaps = [], {}, []
        if set(activities) - {source['component_id'] for source in authorized}:
            gaps.append('some_assigned_sources_not_indexed_or_approved')
        for source in authorized:
            if any(value for key,value in (decoded(source['extraction_coverage']) or {}).items() if key not in ('text','blank')):
                gaps.append('resource_extraction_incomplete')
            if source['resolver_kind'] == 'curriculum_upload':
                path = source['canonical_key']
                if path not in stamps:
                    if len(stamps) >= 24:
                        gaps.append('storage_identity_check_limit')
                        continue
                    try:
                        stamps[path] = self.files.stamp({'key':path})
                    except Exception:
                        stamps[path] = None
                if not stamps[path] or stamps[path] != source['storage_stamp']:
                    gaps.append('stale_or_unavailable_document')
                    continue
            approved.append(source['id'])
        if not approved:
            return self.empty('partial', 'no_verified_current_index')
        profile_id = config.option('STUDIO_KNOWLEDGE_QUERY_PROFILE')
        embedding_profile, vector = None, None
        overview = bool(point_id or component_id) and bool(re.search(r'\b(summary|summari[sz]e|overview)\b',question,re.I))
        transcript = bool(component_id and re.search(r'\btranscript\b',question,re.I))
        if profile_id and not overview:
            embedding_profile = self.store.one("SELECT * FROM studio_knowledge.embedding_profiles WHERE id=%s AND state='active'", [profile_id])
            if embedding_profile and bytes(embedding_profile['input_recipe_sha256']) == INPUT_RECIPE:
                key = (str(profile_id), question)
                try:
                    if key not in self.query_vectors:
                        provider = self.provider_factory(embedding_profile)
                        if (provider.provider,provider.model,provider.dims,provider.revision) != tuple(embedding_profile[k] for k in ('provider','model','dimensions','model_revision')):
                            raise ValueError('embedding_profile_mismatch')
                        vectors, _ = provider.embed([question])
                        self.query_vectors[key] = validate_vectors(vectors,1,embedding_profile['dimensions'])[0]
                    vector = self.query_vectors[key]
                except Exception:
                    gaps.append('query_embedding_unavailable_lexical_only')
            else:
                gaps.append('embedding_profile_unavailable_lexical_only')
        elif not overview:
            gaps.append('semantic_search_disabled_lexical_only')
        rows, limits = retrieve(self.store, params, approved, question, embedding_profile, vector,overview=overview,transcript=transcript)
        gaps += limits
        # Final canonical recheck before constructing server-owned citations.
        current = {r['id'] for r in self.store.rows(authorized_cte() + ' SELECT id FROM authorized', params)}
        if point_id and not self.point_current(point):
            return self.empty('invalid_scope','point_configuration_changed')
        used = {row['source_id'] for row in rows}
        checked = {}
        for source in authorized:
            if source['id'] not in used or source['resolver_kind'] != 'curriculum_upload':
                continue
            path = source['canonical_key']
            if path not in checked:
                try:
                    checked[path] = self.files.stamp({'key':path})
                except Exception:
                    checked[path] = None
            if checked[path] != source['storage_stamp']:
                current.discard(source['id'])
                gaps.append('document_changed_during_search')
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
            result.append(dict(id=source_id, **source, excerpt=row['text'][:1000]))
            if len(result)==4:
                break
        if not result:
            gaps.append('no_matching_authorized_text')
        return {'sources':result,'retrieval':{'attempted':True,'status':'partial' if gaps else 'searched'},
            'limitations':sorted(set(gaps)), 'retrievalMs':round((time.monotonic()-started)*1000,2)}

    def point_current(self, point):
        context = self.tools.context
        saved = self.store.one('SELECT points_json FROM curriculum.web_week_points WHERE module_id=%s AND week_id=%s',
            [context['moduleId'],context.get('_physicalWeekId')])
        current = next((p for p in decoded(saved['points_json']) if p['id']==point['id']),None) if saved else None
        return bool(current and set(current['componentIds'])==set(point['componentIds']))
