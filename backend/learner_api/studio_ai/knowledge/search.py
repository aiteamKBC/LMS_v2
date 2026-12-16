"""Authorized SQL candidate sets, exact pgvector, FTS and acronym RRF."""
import json
from .catalog import VISIBLE
from .text import scope_allows
from .store import decoded
from ..retrieval import MAX_SOURCE_CHARS, query_matcher


def authorized_cte():
    return f'''WITH owned AS MATERIALIZED (
      SELECT pc.curriculum_component_id AS id,min(pw.curriculum_week_id) AS wid,min(pm.curriculum_module_id) AS mid
      FROM "Learner".learner_training_plan_modules pm
      JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
      JOIN "Learner".learner_training_plan_components pc ON pc.plan_week_id=pw.id
      WHERE pm.learner_id=%s AND pc.curriculum_component_id=ANY(%s)
      GROUP BY pc.curriculum_component_id HAVING count(*)=1
    ), owned_week AS MATERIALIZED (
      SELECT pw.curriculum_week_id AS wid,pm.curriculum_module_id AS mid
      FROM "Learner".learner_training_plan_modules pm JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
      WHERE pm.learner_id=%s GROUP BY pw.curriculum_week_id,pm.curriculum_module_id HAVING count(*)=1
    ), authorized AS MATERIALIZED (
      SELECT s.*,d.canonical_key,d.resolver_kind,coalesce(c.title,w.title) AS source_title,
        (SELECT x.coverage FROM studio_knowledge.extractions x WHERE x.id=s.current_extraction_id) AS extraction_coverage
      FROM studio_knowledge.source_associations s
      JOIN studio_knowledge.documents d ON d.id=s.document_id
      JOIN curriculum.modules m ON m.module_catalogue_id=s.module_id
      JOIN curriculum.weeks w ON w.id=s.week_id AND w.module_catalogue_id=s.module_id
      LEFT JOIN curriculum.components c ON c.id=s.component_id AND c.week_id=s.week_id AND c.module_catalogue_id=s.module_id
      WHERE d.environment_namespace=%s AND s.module_id=%s AND s.week_id=%s
      AND {VISIBLE.format('m')} AND {VISIBLE.format('w')}
      AND s.state='current' AND s.local_index_state='approved' AND s.external_processing_state='approved'
      AND s.indexed_revision_sha256=studio_knowledge.source_revision(s.module_id,s.week_id,s.component_id)
      AND s.indexed_revision_sha256=s.canonical_revision_sha256
      AND ((s.component_id=ANY(%s) AND c.id IS NOT NULL AND {VISIBLE.format('c')}
        AND EXISTS(SELECT 1 FROM owned a WHERE a.id=s.component_id AND a.mid=s.module_id AND a.wid=s.week_id))
       OR (s.component_id IS NULL AND %s AND EXISTS(SELECT 1 FROM owned_week a WHERE a.mid=s.module_id AND a.wid=s.week_id)
         AND (s.source_kind<>'point' OR (cardinality(s.member_component_ids)>0 AND s.member_component_ids<@%s::text[]
           AND NOT EXISTS(SELECT 1 FROM unnest(s.member_component_ids) member WHERE NOT EXISTS(
             SELECT 1 FROM owned a JOIN curriculum.components member_source ON member_source.id=a.id
               AND member_source.week_id=a.wid AND member_source.module_catalogue_id=a.mid
             WHERE a.id=member AND a.mid=s.module_id AND a.wid=s.week_id AND {VISIBLE.format('member_source')}
               AND member_source.type IN ('reading','audio','podcast','video','powerpoint')))))))
    )'''


def scope_params(owner, namespace, context, component_ids, include_week):
    # Bound to candidate identities, but count ALL assignments of each identity
    # across the learner's plan. Filtering by week before HAVING would be unsafe.
    return [owner,component_ids,owner,namespace,context['moduleId'],context.get('_physicalWeekId'),component_ids,include_week,component_ids]


CANDIDATES = ''' , candidates AS MATERIALIZED (
 SELECT a.id AS source_id,a.component_id,a.field_locator,a.source_kind,a.scope_manifest,a.source_title,a.canonical_key,
   o.*,t.text,t.text_sha256,t.token_count,t.tsv_simple,t.tsv_english
 FROM authorized a JOIN studio_knowledge.document_versions v ON v.id=a.current_version_id AND v.document_id=a.document_id
 JOIN studio_knowledge.extractions x ON x.id=a.current_extraction_id AND x.raw_sha256=v.raw_sha256 AND x.state='ready'
 JOIN studio_knowledge.chunk_occurrences o ON o.extraction_id=x.id
 JOIN studio_knowledge.chunk_texts t ON t.id=o.chunk_text_id
 WHERE a.id=ANY(%s::uuid[]) AND EXISTS(SELECT 1 FROM jsonb_array_elements(a.scope_manifest->'spans') span
   WHERE span->>'section'=o.section_path AND (span->>'char_start')::integer<=o.char_start
     AND (span->>'char_end')::integer>=o.char_end AND (o.page_start IS NULL OR
      ((span->>'page_start')::integer<=o.page_start AND (span->>'page_end')::integer>=o.page_end)))
), unique_text AS MATERIALIZED (
 SELECT DISTINCT ON (chunk_text_id) chunk_text_id,text,text_sha256,token_count,tsv_simple,tsv_english
 FROM candidates ORDER BY chunk_text_id)
'''

# Only fields required to validate scope and construct the existing citation.
# Search vectors and redundant extraction metadata must not cross the DB boundary.
OCCURRENCE_FIELDS = 'source_id,component_id,canonical_key,locator_kind,page_start,page_end,section_path,char_start,char_end,text,chunk_text_id,scope_manifest'


def rrf(lanes, constant=60):
    scores = {}
    for lane in lanes:
        seen = set()
        for position, identity in enumerate(lane, 1):
            if identity in seen:
                continue
            seen.add(identity)
            scores[identity] = scores.get(identity, 0) + 1 / (constant + position)
    return sorted(scores, key=lambda key: (-scores[key], str(key)))


def retrieve(store, params, source_ids, question, profile=None, vector=None, *, overview=False, transcript=False):
    prefix = authorized_cte() + CANDIDATES
    if transcript:
        prefix = prefix.replace('WHERE a.id=ANY', "WHERE a.field_locator='transcript' AND a.id=ANY")
    args = params + [source_ids]
    if overview:
        return store.rows(prefix + f'SELECT {OCCURRENCE_FIELDS} FROM candidates ORDER BY ordinal,source_id LIMIT 64',args), []
    # One materialized, freshly authorized candidate set for all three lanes.
    # This preserves every ranking formula/limit while removing repeated work
    # and two round trips. Occurrences and final authorization are still re-read.
    lexical_sql = '''SELECT chunk_text_id,
      ts_rank_cd(tsv_english,websearch_to_tsquery('english',%s)) + ts_rank_cd(tsv_simple,websearch_to_tsquery('simple',%s)) AS score
      FROM unique_text WHERE tsv_english@@websearch_to_tsquery('english',%s) OR tsv_simple@@websearch_to_tsquery('simple',%s)
      ORDER BY score DESC,chunk_text_id LIMIT 64'''
    semantic_sql = 'SELECT NULL::uuid AS chunk_text_id,NULL::float8 AS score,NULL::bigint AS embedded_total,NULL::bigint AS total_candidates WHERE false'
    lane_args = args + [question]*4
    if profile and vector is not None:
        semantic_sql = '''SELECT t.chunk_text_id,1-(e.vector <=> %s::vector) AS score,
          count(*) OVER() AS embedded_total,(SELECT count(*) FROM unique_text) AS total_candidates FROM unique_text t
          JOIN studio_knowledge.embeddings e ON e.chunk_text_id=t.chunk_text_id AND e.profile_id=%s
          AND e.input_sha256=t.text_sha256 AND e.dimensions=%s
          ORDER BY e.vector <=> %s::vector,t.chunk_text_id LIMIT 64'''
        lane_args += [json.dumps(vector),profile['id'],profile['dimensions'],json.dumps(vector)]
    # Independent lane: FTS cannot find an expanded phrase from initials alone.
    text_sql = '''SELECT chunk_text_id,text,string_agg(DISTINCT source_title,' ') AS titles
        FROM candidates GROUP BY chunk_text_id,text ORDER BY chunk_text_id LIMIT 1001'''
    lane_rows = store.rows(prefix + f''', lexical AS MATERIALIZED ({lexical_sql}),
      semantic AS MATERIALIZED ({semantic_sql}), terms AS MATERIALIZED ({text_sql})
      SELECT 'lexical' AS lane,chunk_text_id,score::float8,NULL::bigint AS embedded_total,NULL::bigint AS total_candidates,NULL::text AS text,NULL::text AS titles FROM lexical
      UNION ALL SELECT 'semantic',chunk_text_id,score,embedded_total,total_candidates,NULL,NULL FROM semantic
      UNION ALL SELECT 'terms',chunk_text_id,NULL,NULL,NULL,text,titles FROM terms''',lane_args)
    # UNION ALL branch ordering is not a contract; reapply the original ties.
    lexical = sorted((r for r in lane_rows if r['lane']=='lexical'),key=lambda r:(-r['score'],str(r['chunk_text_id'])))
    semantic = sorted((r for r in lane_rows if r['lane']=='semantic'),key=lambda r:(-r['score'],str(r['chunk_text_id'])))
    texts = sorted((r for r in lane_rows if r['lane']=='terms'),key=lambda r:str(r['chunk_text_id']))
    matcher = query_matcher(question)
    acronym, scanned, limited = [], 0, False
    for row in texts:
        if scanned + len(row['text']) > MAX_SOURCE_CHARS:
            limited = True
            break
        scanned += len(row['text'])
        score = matcher(row['text'] + ' ' + (row['titles'] or ''))
        if score:
            acronym.append((score, row['chunk_text_id']))
    acronym.sort(key=lambda value: (-value[0], str(value[1])))
    limitations = ['acronym_scan_limit'] if limited or len(texts)>1000 else []
    if vector is not None and texts and (not semantic or semantic[0]['embedded_total'] != semantic[0]['total_candidates']):
        limitations.append('semantic_coverage_incomplete')
    ranked = rrf([[r['chunk_text_id'] for r in lexical], [r['chunk_text_id'] for r in semantic if r['score']>0], [r[1] for r in acronym[:64]]])
    if not ranked:
        return [], limitations
    occurrences = store.rows(prefix + f'SELECT {OCCURRENCE_FIELDS} FROM candidates WHERE chunk_text_id=ANY(%s::uuid[]) ORDER BY source_id,page_start,char_start', args + [ranked[:32]])
    by_chunk = {}
    for row in occurrences:
        # Defense in depth against malformed or changed manifests.
        if scope_allows(decoded(row['scope_manifest']), row):
            by_chunk.setdefault(row['chunk_text_id'], []).append(row)
    return [row for key in ranked for row in by_chunk.get(key, [])], limitations
