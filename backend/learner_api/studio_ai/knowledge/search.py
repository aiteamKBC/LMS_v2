"""Authorized SQL candidate sets, exact pgvector, FTS and acronym RRF."""
import struct
import re
from curriculum_api.week_visibility import visible_child_sql, visible_week_sql
from learner_api.module_placement_sql import current_module_sql
from .text import scope_allows
from .store import decoded
from ..retrieval import STOP, terms
from .ranking import question_focus, single_letter_identifiers, definition_patterns


ASSIGNMENT_CTES = '''WITH plan_modules AS MATERIALIZED (
      SELECT pm.id,coalesce(nullif(pm.curriculum_module_id,''),nullif(pm.module_ref,'')) AS mid,
        pm.free_course_ref
      FROM "Learner".learner_training_plan_modules pm WHERE pm.learner_id=%s
    ), plan_weeks AS MATERIALIZED (
      SELECT pw.id,pm.mid,coalesce(nullif(pw.curriculum_week_id,''),nullif(pw.week_ref,'')) AS wid,
        pm.free_course_ref,pw.free_week_ref
      FROM plan_modules pm JOIN "Learner".learner_training_plan_weeks pw ON pw.plan_module_id=pm.id
    ), plan_components AS MATERIALIZED (
      SELECT coalesce(nullif(pc.curriculum_component_id,''),nullif(pc.component_ref,'')) AS id,
        pw.mid,pw.wid,pw.free_course_ref,pw.free_week_ref,pc.free_component_ref
      FROM plan_weeks pw JOIN "Learner".learner_training_plan_components pc ON pc.plan_week_id=pw.id
    ), owned AS MATERIALIZED (
      SELECT id,min(wid) AS wid,min(mid) AS mid FROM plan_components
      WHERE id=ANY(%s) GROUP BY id
      HAVING count(*)=1 AND min(mid)=%s AND min(wid)=%s
        AND bool_and(free_course_ref IS NULL AND free_week_ref IS NULL AND free_component_ref IS NULL)
    ), owned_week AS MATERIALIZED (
      SELECT mid,wid FROM plan_weeks WHERE mid=%s AND wid=%s GROUP BY mid,wid
      HAVING count(*)=1 AND bool_and(free_course_ref IS NULL AND free_week_ref IS NULL)
    )'''


def authorized_cte():
    # The weekly reader remains the first gate. Recheck the exact saved owner
    # and all their placements here: filtering to this week before counting
    # would conceal a duplicate component assigned in another week/module.
    # Production retains legacy refs; a populated canonical ID always wins.
    return ASSIGNMENT_CTES + f''', authorized AS MATERIALIZED (
      SELECT s.*,d.canonical_key,d.resolver_kind,coalesce(c.title,w.title) AS source_title,
        (SELECT x.coverage FROM studio_knowledge.extractions x WHERE x.id=s.current_extraction_id) AS extraction_coverage
      FROM studio_knowledge.source_associations s
      JOIN studio_knowledge.documents d ON d.id=s.document_id
      JOIN curriculum.modules m ON m.module_catalogue_id=s.module_id
      JOIN curriculum.weeks w ON w.id=s.week_id AND w.module_catalogue_id=s.module_id
      LEFT JOIN curriculum.components c ON c.id=s.component_id AND c.week_id=s.week_id AND c.module_catalogue_id=s.module_id
      WHERE d.environment_namespace=%s AND s.module_id=%s AND s.week_id=%s
      AND {current_module_sql('m')} AND {visible_week_sql('w')}
      AND s.state='current' AND s.local_index_state='approved' AND s.external_processing_state='approved'
      AND s.indexed_revision_sha256=studio_knowledge.source_revision(s.module_id,s.week_id,s.component_id)
      AND s.indexed_revision_sha256=s.canonical_revision_sha256
      AND ((s.component_id=ANY(%s) AND c.id IS NOT NULL AND {visible_child_sql('c')}
        AND EXISTS(SELECT 1 FROM owned a WHERE a.id=s.component_id AND a.mid=s.module_id AND a.wid=s.week_id))
       OR (s.component_id IS NULL AND %s AND EXISTS(SELECT 1 FROM owned_week a WHERE a.mid=s.module_id AND a.wid=s.week_id)
         AND (s.source_kind<>'point' OR (cardinality(s.member_component_ids)>0 AND s.member_component_ids<@%s::text[]
           AND NOT EXISTS(SELECT 1 FROM unnest(s.member_component_ids) member WHERE NOT EXISTS(
             SELECT 1 FROM owned a JOIN curriculum.components member_source ON member_source.id=a.id
               AND member_source.week_id=a.wid AND member_source.module_catalogue_id=a.mid
             WHERE a.id=member AND a.mid=s.module_id AND a.wid=s.week_id AND {visible_child_sql('member_source')}
               AND member_source.type IN ('reading','audio','podcast','video','powerpoint')))))))
    )'''


def scope_params(owner, namespace, context, component_ids, include_week):
    from learner_api import canonical_learning
    from learner_api.studio_scope import assigned_component_ids
    from old_otjh.service import ServiceError
    profiles = canonical_learning.query('SELECT enrolment_id,learner_type FROM "Learner".learners WHERE id=%s', [owner])
    if len(profiles) != 1:
        raise ServiceError('Learner not found.', 'not_found', 404)
    profile = profiles[0]
    mid, wid = context['moduleId'], context.get('_physicalWeekId')
    from ..assignment_scope import ResolvedAssignment
    resolved = getattr(context, 'assignment_scope', context.get('_assignmentScope'))
    if resolved is not None:
        if not isinstance(resolved, ResolvedAssignment) or not resolved.matches(owner, profile, context):
            raise ServiceError('The assigned scope could not be verified.', 'invalid_scope', 403)
        owned = resolved.components
    else:
        # Callers without the canonical request resolver retain the existing
        # Weekly gate. A client dictionary or a changed owner/week is no proof.
        owned = assigned_component_ids(profile['learner_type'], profile['enrolment_id'], mid, wid)
    allowed = [cid for cid in component_ids if cid in owned]
    return [owner, allowed, mid, wid, mid, wid, namespace, mid, wid, allowed, include_week, allowed]


CANDIDATES = ''' , candidates AS MATERIALIZED (
 SELECT a.id AS source_id,a.component_id,a.field_locator,a.source_kind,a.scope_manifest,a.source_title,a.canonical_key,
   o.*,t.text,t.text_sha256
 FROM authorized a JOIN studio_knowledge.document_versions v ON v.id=a.current_version_id AND v.document_id=a.document_id
 JOIN studio_knowledge.extractions x ON x.id=a.current_extraction_id AND x.raw_sha256=v.raw_sha256 AND x.state='ready'
 JOIN studio_knowledge.chunk_occurrences o ON o.extraction_id=x.id
 JOIN studio_knowledge.chunk_texts t ON t.id=o.chunk_text_id
 WHERE a.id=ANY(%s::uuid[]) AND EXISTS(SELECT 1 FROM jsonb_array_elements(a.scope_manifest->'spans') span
   WHERE span->>'section'=o.section_path AND (span->>'char_start')::integer<=o.char_start
     AND (span->>'char_end')::integer>=o.char_end AND (o.page_start IS NULL OR
      ((span->>'page_start')::integer<=o.page_start AND (span->>'page_end')::integer>=o.page_end)))
), unique_text AS MATERIALIZED (
 SELECT DISTINCT ON (chunk_text_id) chunk_text_id,text_sha256
 FROM candidates ORDER BY chunk_text_id)
'''

# Only fields required to validate scope and construct the existing citation.
# Search vectors and redundant extraction metadata must not cross the DB boundary.
OCCURRENCE_FIELDS = 'source_id,component_id,canonical_key,locator_kind,page_start,page_end,section_path,char_start,char_end,text,chunk_text_id,scope_manifest'


def occurrence_projection(alias, compact_scope=True):
    fields = [alias+'.'+field for field in OCCURRENCE_FIELDS.split(',') if field != 'scope_manifest']
    if compact_scope:
        # SQL authorization and neighbour selection still use the full manifest.
        # Python rechecks only this section/page, so return its exact original
        # spans instead of repeating every approved page for every search hit.
        fields.append(f"""jsonb_build_object('spans',COALESCE((
            SELECT jsonb_agg(s.span ORDER BY s.ordinal_no)
            FROM jsonb_array_elements({alias}.scope_manifest->'spans') WITH ORDINALITY s(span,ordinal_no)
            WHERE s.span->>'section'={alias}.section_path AND ({alias}.page_start IS NULL OR
              ((s.span->>'page_start')::integer<={alias}.page_start AND (s.span->>'page_end')::integer>={alias}.page_end))
            ),'[]'::jsonb)) AS scope_manifest""")
    else:
        fields.append(alias+'.scope_manifest')
    return ','.join(fields)


def query_vector_text(vector):
    """Nine significant digits round-trip pgvector's exact float32 values."""
    values = struct.unpack('!'+str(len(vector))+'f',struct.pack('!'+str(len(vector))+'f',*vector))
    return '['+','.join(format(value,'.9g') for value in values)+']'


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


def acronym_patterns(question):
    """Query-derived initials, never a dictionary asserting curriculum definitions."""
    raw = re.findall(r'[a-z]+', question.casefold())
    words = [word for word in raw if word not in STOP]
    abbreviations = {word.lower() for word in re.findall(r'\b[A-Z]{2,8}\b', question)}
    if len(words) == 1 and 2 <= len(words[0]) <= 8:
        abbreviations.add(words[0])
    initials = set()
    for sequence in (raw, words):
        for size in range(2, 9):
            for start in range(len(sequence)-size+1):
                phrase = sequence[start:start+size]
                if phrase[0] not in STOP and phrase[-1] not in STOP and sum(w not in STOP for w in phrase)>=2:
                    initials.add(''.join(w[0] for w in phrase))
    # A separator cannot cross sentences. Optional stop words allow e.g.
    # "Project and Risk ..." as well as consecutive word initials.
    separator = r"[ ,:()/-]+(?:(?:" + '|'.join(sorted(STOP)) + r")[ ,:()/-]+)*"
    expanded = [r"\m" + separator.join(letter+r"[a-z]*" for letter in abbr) + r"\M" for abbr in sorted(abbreviations)]
    patterns = expanded + ([r"\m(?:"+'|'.join(sorted(initials))+r")\M"] if initials else [])
    return '|'.join(patterns) or '(?!)'


def lexical_query(question):
    # Natural questions should not require every question word to occur in the
    # same chunk. English stemming covers communicate/communication; the simple
    # vector preserves exact abbreviations. Only word tokens enter tsquery text.
    words = terms(question) - {'should', 'whether', 'was', 'were', 'do', 'did', 'help', 'check', 'give', 'their', 'its'}
    words |= {word.casefold() for word in single_letter_identifiers(question)}
    return ' OR '.join(sorted(words))


def comparison_queries(question):
    if not re.search(r'\b(compare|comparison|difference|versus|vs)\b', question, re.I):
        return []
    parts = re.split(r'\b(?:with|versus|vs\.?|and)\b', question, maxsplit=3, flags=re.I)
    queries = [lexical_query(re.sub(r'\b(compare|comparison|difference|between)\b','',p,flags=re.I)) for p in parts]
    return [q for q in queries if q] if len(queries)>1 else []


def expand_context(row):
    """Join overlapping authorized neighbours; preserve exact source characters."""
    pieces = decoded(row.pop('context_parts', None)) or [row]
    pieces = sorted((p for p in pieces if scope_allows(decoded(row['scope_manifest']), p)), key=lambda p:p['char_start'])
    if not pieces:
        return row
    anchor = next(i for i,p in enumerate(pieces) if p['char_start']==row['char_start'] and p['char_end']==row['char_end'])
    left, right = anchor, anchor
    while left > 0 and pieces[left-1]['char_end'] >= pieces[left]['char_start']:
        left -= 1
    while right+1 < len(pieces) and pieces[right]['char_end'] >= pieces[right+1]['char_start']:
        right += 1
    disconnected = left > 0 or right+1 < len(pieces)
    pieces = pieces[left:right+1]
    text, end = pieces[0]['text'], pieces[0]['char_end']
    for piece in pieces[1:]:
        if piece['char_start'] > end:
            # Never silently join across a withheld interval.
            break
        text += piece['text'][max(0, end-piece['char_start']):]
        end = max(end, piece['char_end'])
    complete = bool(row.pop('section_complete', False)) and not disconnected
    # Neighbour windows may still start/end mid-sentence. Discard those boundary
    # fragments instead of inviting the model to complete a clipped definition.
    if pieces[0]['char_start'] > 0:
        boundary = re.search(r'[.!?](?:\s+|$)', text)
        if boundary:
            text = text[boundary.end():]
    if not complete and text and text[-1] not in '.!?':
        boundaries = list(re.finditer(r'[.!?](?:\s+|$)', text))
        if boundaries:
            text = text[:boundaries[-1].end()].rstrip()
    row['text'] = text
    row['context_complete'] = complete
    return row


def retrieve(store, params, source_ids, question, profile=None, vector=None, *, overview=False, transcript=False, deduplicate_sources=False, compact_scope=True, result_limit=None, body_only=False, case_components=(), case_terms=()):
    prefix = authorized_cte() + CANDIDATES
    if transcript:
        prefix = prefix.replace('WHERE a.id=ANY', "WHERE a.field_locator='transcript' AND a.id=ANY")
    if body_only:
        prefix = prefix.replace('WHERE a.id=ANY', "WHERE (a.resolver_kind='curriculum_upload' OR a.field_locator IN ('readingContent','lessonContent','transcript')) AND a.id=ANY")
    args = params + [source_ids]
    if case_terms:
        # A chapter may contain the answer to a named-case question. Filter by
        # case evidence inside the authorized corpus, never by title alone.
        prefix = prefix.replace('AND EXISTS(SELECT 1 FROM jsonb_array_elements(a.scope_manifest',
            '''AND (a.component_id=ANY(%s::text[]) OR NOT EXISTS(
                SELECT 1 FROM unnest(%s::text[]) pattern WHERE NOT (t.text ~* pattern)))
            AND EXISTS(SELECT 1 FROM jsonb_array_elements(a.scope_manifest''')
        args += [list(case_components), [r'\m'+re.escape(term)+r'\M' for term in case_terms]]
    if overview:
        return store.rows(prefix + f'SELECT {occurrence_projection("h",compact_scope)} FROM candidates h ORDER BY ordinal,source_id LIMIT 64',args), []
    lexical_sql = """SELECT u.chunk_text_id,
      ts_rank_cd(tsv_english,websearch_to_tsquery('english',%s)) + ts_rank_cd(tsv_simple,websearch_to_tsquery('simple',%s)) AS score
      FROM studio_knowledge.chunk_texts t JOIN unique_text u ON u.chunk_text_id=t.id
      WHERE tsv_english@@websearch_to_tsquery('english',%s) OR tsv_simple@@websearch_to_tsquery('simple',%s)
      ORDER BY score DESC,chunk_text_id LIMIT 64"""
    semantic_sql = 'SELECT NULL::uuid AS chunk_text_id,NULL::float8 AS score,NULL::bigint AS embedded_total,NULL::bigint AS total_candidates WHERE false'
    lane_args = list(args)
    if profile and vector is not None:
        prefix += ', query_vector AS MATERIALIZED (SELECT %s::vector AS value)'
        lane_args.append(query_vector_text(vector))
    focus = question_focus(question)
    lane_args += [lexical_query(focus)]*4
    if profile and vector is not None:
        semantic_sql = """SELECT t.chunk_text_id,1-(e.vector <=> q.value) AS score,
          count(*) OVER() AS embedded_total,(SELECT count(*) FROM unique_text) AS total_candidates FROM unique_text t
          CROSS JOIN query_vector q
          JOIN studio_knowledge.embeddings e ON e.chunk_text_id=t.chunk_text_id AND e.profile_id=%s
          AND e.input_sha256=t.text_sha256 AND e.dimensions=%s
          JOIN studio_knowledge.embedding_profiles p ON p.id=e.profile_id AND p.state='active'
          ORDER BY e.vector <=> q.value,t.chunk_text_id LIMIT 64"""
        lane_args += [profile['id'],profile['dimensions']]
    # Evaluate the independent initials/OR-term lane in SQL over ALL authorized
    # candidates. No UUID-prefix scan, text transfer or character-budget cutoff.
    search_terms = terms(focus) | {word.casefold() for word in single_letter_identifiers(focus)}
    term_patterns = [r'\m'+re.escape(term)+r'\M' for term in sorted(search_terms)[:64]]
    lane_args += [term_patterns, acronym_patterns(focus)]
    definitions=definition_patterns(focus,postgres=True)
    definition_sql=''
    if definitions:
        definition_sql='+ 4*(SELECT count(*) FROM unnest(%s::text[]) pattern WHERE body ~* pattern)'
        lane_args.append(definitions)
    lane_args.append(comparison_queries(focus))
    # The adapter exposes only the highest ranked window for each source section
    # or physical page. Eliminate its duplicate windows BEFORE expanding and
    # transferring text, retaining exactly the same winning window and ordering.
    hit_projection = ('''SELECT DISTINCT ON(c.source_id,c.locator_kind,c.page_start,c.page_end,c.section_path) c.*,r.rank
        FROM ranked r JOIN candidates c USING(chunk_text_id)
        ORDER BY c.source_id,c.locator_kind,c.page_start,c.page_end,c.section_path,r.rank DESC,c.chunk_text_id,c.char_start'''
        if deduplicate_sources else 'SELECT c.*,r.rank FROM ranked r JOIN candidates c USING(chunk_text_id)')
    # Deduplicate physical pages before the transport bound. Source diversity is
    # a soft passage-selection preference, never a reason to discard an answer.
    if result_limit is not None:
        if type(result_limit) is not int or not 4 <= result_limit <= 32:
            raise ValueError('result_limit')
        hit_projection = f"""SELECT * FROM ({hit_projection}) d
          ORDER BY rank DESC,chunk_text_id,source_id,page_start,char_start
          LIMIT {result_limit}"""
    sql = prefix + f""", lexical AS MATERIALIZED ({lexical_sql}),
      semantic AS MATERIALIZED ({semantic_sql}),
      term_text AS MATERIALIZED (SELECT chunk_text_id,max(text) AS body
        FROM candidates GROUP BY chunk_text_id),
      term_scores AS (SELECT chunk_text_id,
        2*(SELECT count(*) FROM unnest(%s::text[]) pattern WHERE body ~* pattern)
        + 3*CAST(body ~* %s AS integer) {definition_sql} AS score FROM term_text),
      acronym AS MATERIALIZED (SELECT * FROM term_scores WHERE score>0 ORDER BY score DESC,chunk_text_id LIMIT 64),
      facet_best AS MATERIALIZED (
        SELECT best.chunk_text_id FROM unnest(%s::text[]) q(query)
        CROSS JOIN LATERAL (SELECT u.chunk_text_id FROM unique_text u JOIN studio_knowledge.chunk_texts t ON t.id=u.chunk_text_id
          JOIN term_text tt ON tt.chunk_text_id=u.chunk_text_id
          WHERE t.tsv_english@@websearch_to_tsquery('english',q.query) OR t.tsv_simple@@websearch_to_tsquery('simple',q.query)
          ORDER BY (t.tsv_english@@plainto_tsquery('english',replace(q.query,' OR ',' '))) DESC,
            ts_rank_cd(t.tsv_english,websearch_to_tsquery('english',q.query))+
            ts_rank_cd(t.tsv_simple,websearch_to_tsquery('simple',q.query)) DESC,u.chunk_text_id LIMIT 1) best),
      lanes AS (
        SELECT chunk_text_id,1.0/(60+row_number() OVER(ORDER BY score DESC,chunk_text_id)) AS score FROM lexical
        UNION ALL SELECT chunk_text_id,score/(60+row_number() OVER(ORDER BY score DESC,chunk_text_id)) FROM semantic WHERE score>0
        UNION ALL SELECT chunk_text_id,0.5/(60+row_number() OVER(ORDER BY score DESC,chunk_text_id)) FROM acronym),
      ranked AS MATERIALIZED (SELECT chunk_text_id,sum(score) AS rank FROM (
        SELECT * FROM lanes UNION ALL SELECT chunk_text_id,1.0/61 FROM facet_best) balanced
        GROUP BY chunk_text_id ORDER BY rank DESC,chunk_text_id LIMIT 96),
      hits AS MATERIALIZED ({hit_projection})
      SELECT {occurrence_projection('h',compact_scope)},h.rank,
        (SELECT jsonb_agg(jsonb_build_object('text',nt.text,'char_start',n.char_start,'char_end',n.char_end,
          'section_path',n.section_path,'page_start',n.page_start,'page_end',n.page_end) ORDER BY n.ordinal)
         FROM studio_knowledge.chunk_occurrences n JOIN studio_knowledge.chunk_texts nt ON nt.id=n.chunk_text_id
         WHERE n.extraction_id=h.extraction_id
         AND n.section_path=h.section_path AND n.page_start IS NOT DISTINCT FROM h.page_start
         AND n.page_end IS NOT DISTINCT FROM h.page_end AND n.ordinal BETWEEN h.ordinal-1 AND h.ordinal+1
         AND EXISTS(SELECT 1 FROM jsonb_array_elements(h.scope_manifest->'spans') span
           WHERE span->>'section'=n.section_path AND (span->>'char_start')::integer<=n.char_start
             AND (span->>'char_end')::integer>=n.char_end AND (n.page_start IS NULL OR
               ((span->>'page_start')::integer<=n.page_start AND (span->>'page_end')::integer>=n.page_end)))) AS context_parts,
        NOT EXISTS(SELECT 1 FROM studio_knowledge.chunk_occurrences n WHERE n.extraction_id=h.extraction_id
          AND n.section_path=h.section_path AND n.page_start IS NOT DISTINCT FROM h.page_start
          AND n.page_end IS NOT DISTINCT FROM h.page_end AND n.ordinal NOT BETWEEN h.ordinal-1 AND h.ordinal+1) AS section_complete,
        EXISTS(SELECT 1 FROM unique_text) AND NOT EXISTS(SELECT 1 FROM semantic WHERE embedded_total=total_candidates) AS semantic_incomplete
      FROM hits h ORDER BY h.rank DESC,h.chunk_text_id,h.source_id,h.page_start,h.char_start"""
    rows = store.rows(sql,lane_args)
    limitations = ['semantic_coverage_incomplete'] if vector is not None and rows and rows[0]['semantic_incomplete'] else []
    expanded = [expand_context(row) for row in rows if scope_allows(decoded(row['scope_manifest']), row)]
    return [row for row in expanded if row['text'].strip()], limitations
