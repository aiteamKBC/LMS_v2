"""Canonical identities for achievement readers, independent of metric formulas.

Historical snapshots belong to their owning tables. This projection exposes only
official, non-excluded progress relationships for a learner's resolved standard.
It does not turn a mapping into achievement: callers retain acceptance/completion
rules and deduplicate their own activity or standard coverage population.
"""


def equivalent_definition_condition(left, right):
    """Exact official equivalence, never a code-only or fuzzy text match.

    Arguments are internal SQL aliases. EXISTS consumers retain one row per
    stored mapping and never replace its historical identity or metadata.
    """
    return f'''{left}.standard_ref={right}.standard_ref
        AND {left}.ksb_code={right}.ksb_code
        AND {left}.ksb_description={right}.ksb_description
        AND {left}.ksb_type={right}.ksb_type
        AND nullif(btrim({left}.ksb_description),'') IS NOT NULL
        AND nullif(btrim({left}.ksb_type),'') IS NOT NULL'''


def version_definition_condition(definition, version):
    return f'''{definition}.standard_ref={version}.standard_ref
        AND ({definition}.standard_version={version}.standard_version OR EXISTS (
            SELECT 1 FROM curriculum.ksb_standard_definitions equivalent
            WHERE equivalent.standard_ref={version}.standard_ref
              AND equivalent.standard_version={version}.standard_version
              AND {equivalent_definition_condition(definition, 'equivalent')}))'''


def pin_learner_standard(cursor, learner_id):
    """Pin once, under the owner row lock; definitions are never synthesized."""
    cursor.execute('''SELECT l.standard_ref,l.standard_version,p.standard_ref,p.standard_version
        FROM "Learner".learners l LEFT JOIN curriculum.programmes p ON p.programme_id=l.programme_id
        WHERE l.id=%s FOR UPDATE OF l''', [learner_id])
    row = cursor.fetchone()
    if not row:
        raise ValueError('Learner identity no longer exists.')
    reference, version = row[:2] if row[0] is not None else row[2:]
    if not reference or not version:
        return None
    if row[0] and row[2] and row[0] != row[2]:
        raise ValueError('Pinned learner standard conflicts with the programme standard.')
    cursor.execute('SELECT 1 FROM curriculum.ksb_standard_versions WHERE standard_ref=%s AND standard_version=%s', [reference,version])
    if not cursor.fetchone():
        return None
    if row[0] is None:
        cursor.execute('''UPDATE "Learner".learners SET standard_ref=%s,standard_version=%s
            WHERE id=%s AND standard_ref IS NULL AND standard_version IS NULL''', [reference,version,learner_id])
        if cursor.rowcount != 1:
            raise ValueError('Incomplete learner standard pin requires reconciliation.')
    return reference,version


def learner_definition_condition(definition_alias, learner_id_sql):
    """Eligibility of an authored definition for one canonical learner owner."""
    return f'''EXISTS (SELECT 1 FROM "Learner".learners ksb_owner
        LEFT JOIN curriculum.programmes ksb_programme ON ksb_programme.programme_id=ksb_owner.programme_id
        JOIN curriculum.ksb_standard_versions ksb_version
          ON ksb_version.standard_ref=coalesce(ksb_owner.standard_ref,ksb_programme.standard_ref)
         AND ksb_version.standard_version=coalesce(ksb_owner.standard_version,ksb_programme.standard_version)
        WHERE ksb_owner.id={learner_id_sql}
          AND {version_definition_condition(definition_alias, 'ksb_version')}
          AND (ksb_owner.standard_ref IS NULL OR ksb_programme.standard_ref IS NULL
               OR ksb_owner.standard_ref=ksb_programme.standard_ref))'''


def official_progress_relation(*, progress_relation=None):
    """One row per eligible progress/position, with authoritative definition text.

    A learner pin wins over the programme version. A conflicting programme
    reference is ineligible; another version of the same standard remains pinned.
    Without a learner pin the programme's exact registered pair is used. Missing
    pairs never resolve by code, title, or latest-version heuristics. Another
    version is eligible only through exact official definition equivalence;
    the returned ID/version remain the stored historical identity.

    ``progress_relation='canonical'`` is reserved for a caller-owned CTE that
    has already applied the mandatory learner and deleted-row predicates.  It
    keeps the eligibility projection identical while making the learner scope
    the first relation in the plan.  The default remains the complete canonical
    relation used by existing cross-learner consumers.
    """
    if progress_relation not in (None, 'canonical'):
        raise ValueError('Unsupported progress relation.')
    if progress_relation == 'canonical':
        # The learner's own KSB links are found first and materialized, then
        # the pin/definition rules run over that small set. Left to plan the
        # joins freely, Postgres estimates owner x definitions at one row,
        # multiplies every scoped entry by it (559k rows for one 46-learner
        # caseload on Dev) and probes the KSB table once per product row.
        return f'''(WITH scoped AS MATERIALIZED (
            SELECT k.progress_id,k.position,k.standard_ksb_id,k.classification,
                k.weight,k.weight_class,k.source_type,k.source_id,k.mapping_status,
                k.is_excluded,k.legacy_definition_snapshot,k.exclusion_reason,
                k.exclusion_metadata,entry.learner_id
            FROM canonical entry
            JOIN "Learner".ksb_learner_progress k ON k.progress_id=entry.id
            WHERE k.is_excluded=false AND k.mapping_status='verified'
              AND entry.free_course_ref IS NULL
              AND entry.free_component_ref IS NULL
        ) SELECT entry.progress_id,entry.position,entry.standard_ksb_id,
            d.ksb_code,d.ksb_description,entry.classification,entry.weight,entry.weight_class,
            entry.source_type,entry.source_id,entry.mapping_status,entry.is_excluded,
            entry.legacy_definition_snapshot,entry.exclusion_reason,entry.exclusion_metadata,
            d.standard_ref,d.standard_version
        FROM scoped entry
        JOIN "Learner".learners owner ON owner.id=entry.learner_id
        LEFT JOIN curriculum.programmes programme ON programme.programme_id=owner.programme_id
        JOIN curriculum.ksb_standard_versions version
          ON version.standard_ref=coalesce(owner.standard_ref,programme.standard_ref)
         AND version.standard_version=coalesce(owner.standard_version,programme.standard_version)
        JOIN curriculum.ksb_standard_definitions d ON d.id=entry.standard_ksb_id
          AND {version_definition_condition('d', 'version')}
        WHERE (owner.standard_ref IS NULL OR programme.standard_ref IS NULL
               OR owner.standard_ref=programme.standard_ref))'''
    if progress_relation is None:
        source = '''FROM "Learner".ksb_learner_progress k
        JOIN "Learner".learner_progress_entries entry ON entry.id=k.progress_id'''
        deleted = 'AND entry.deleted_at IS NULL'
    else:
        source = '''FROM canonical entry
        JOIN "Learner".ksb_learner_progress k ON k.progress_id=entry.id'''
        deleted = ''
    return f'''(SELECT k.progress_id,k.position,k.standard_ksb_id,
        d.ksb_code,d.ksb_description,k.classification,k.weight,k.weight_class,
        k.source_type,k.source_id,k.mapping_status,k.is_excluded,
        k.legacy_definition_snapshot,k.exclusion_reason,k.exclusion_metadata,
        d.standard_ref,d.standard_version
        {source}
        JOIN "Learner".learners owner ON owner.id=entry.learner_id
        LEFT JOIN curriculum.programmes programme ON programme.programme_id=owner.programme_id
        JOIN curriculum.ksb_standard_versions version
          ON version.standard_ref=coalesce(owner.standard_ref,programme.standard_ref)
         AND version.standard_version=coalesce(owner.standard_version,programme.standard_version)
        JOIN curriculum.ksb_standard_definitions d ON d.id=k.standard_ksb_id
          AND {version_definition_condition('d', 'version')}
        WHERE k.is_excluded=false AND k.mapping_status='verified'
          {deleted}
          AND entry.free_course_ref IS NULL
          AND entry.free_component_ref IS NULL
          AND (owner.standard_ref IS NULL OR programme.standard_ref IS NULL
               OR owner.standard_ref=programme.standard_ref))'''


def official_evidenced_codes_sql():
    """Scoped accepted-evidence codes from a caller-owned ``canonical`` CTE.

    Keeping this in the KSB domain prevents batch readers from reimplementing
    the pinned-standard and verified-mapping eligibility rules. The caller must
    scope ``canonical`` to accepted, non-deleted main-programme progress.
    """
    return f'''SELECT entry.learner_id,d.ksb_code
        FROM canonical entry
        JOIN "Learner".ksb_learner_progress k ON k.progress_id=entry.id
        JOIN "Learner".learners owner ON owner.id=entry.learner_id
        LEFT JOIN curriculum.programmes programme ON programme.programme_id=owner.programme_id
        JOIN curriculum.ksb_standard_versions version
          ON version.standard_ref=coalesce(owner.standard_ref,programme.standard_ref)
         AND version.standard_version=coalesce(owner.standard_version,programme.standard_version)
        JOIN curriculum.ksb_standard_definitions d ON d.id=k.standard_ksb_id
          AND {version_definition_condition('d', 'version')}
        WHERE k.is_excluded=false AND k.mapping_status='verified'
          AND entry.free_course_ref IS NULL AND entry.free_component_ref IS NULL
          AND (owner.standard_ref IS NULL OR programme.standard_ref IS NULL
               OR owner.standard_ref=programme.standard_ref)
          AND d.ksb_code IS NOT NULL
        GROUP BY entry.learner_id,d.ksb_code'''


def point_counts_sql(*, exclude_native=False):
    """Existing accepted-evidence point formula over canonical eligible links."""
    excluded = "AND NOT (p.id=ANY(%s))" if exclude_native else ""
    return f'''WITH canonical AS (
        SELECT p.id,p.learner_id,p.accepted,p.activity_status,
            p.free_course_ref,p.free_component_ref
        FROM "Learner".learner_progress_entries p
        WHERE p.learner_id=%s AND p.deleted_at IS NULL {excluded}
    ), links AS (
        SELECT DISTINCT ON (k.ksb_code,p.id) k.ksb_code AS code,p.id,
            k.ksb_description AS description,k.position,p.accepted,
            (p.activity_status='completed' AND p.accepted IS TRUE) AS achieved
        FROM canonical p
        JOIN {official_progress_relation(progress_relation='canonical')} k ON k.progress_id=p.id
        WHERE k.ksb_code IS NOT NULL
        ORDER BY k.ksb_code,p.id,k.position
    ) SELECT code,(array_agg(description ORDER BY id,position))[1] AS description,
        count(*) AS "evidenceCount",count(*) FILTER (WHERE achieved) AS completed,
        count(*) FILTER (WHERE accepted IS TRUE) AS "pointsAchieved"
        FROM links GROUP BY code ORDER BY min(id),code'''
