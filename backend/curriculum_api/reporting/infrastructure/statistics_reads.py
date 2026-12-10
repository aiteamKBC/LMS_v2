"""Exact grouped catalogue and latest-attempt PostgreSQL read contracts."""


def _grouped_rows(
    table,
    fields,
    active,
    ids,
    *,
    AUTHORING_KSB_MAPPINGS_TABLE,
    _STRIP_CHARS,
    can_select,
    fetch_all,
    quote_ident,
    read_source,
    uses_status,
):
    if uses_status(table):
        fields = (*fields, 'status')
    if table == AUTHORING_KSB_MAPPINGS_TABLE and 'source_id' in fields:
        # The standard the mapping's key belongs to; it decides the coverage
        # identity over the stored source_id text (mappings_with_inferred_sources).
        fields = (*fields, 'standard_source_id')
    fields = [quote_ident(field) for field in fields if can_select(table, field)]
    selections, groups, params = list(fields), list(fields), []
    if table == AUTHORING_KSB_MAPPINGS_TABLE:
        # Stats only test whether a mapping is component-owned; they never
        # display or resolve its component id. Preserve Python strip rules.
        expression = "case when length(btrim(component_id, %s)) > 0 then 'mapped' else '' end"
        selections.append(expression + ' as component_id')
        groups.append(str(len(selections)))
        params.append(_STRIP_CHARS)
    return active(fetch_all(
        f'select {", ".join(selections)}, count(*) as _stats_count '
        f'from {read_source(table)} '
        f'where module_catalogue_id in ({", ".join(["%s"] * len(ids))}) '
        f'group by {", ".join(groups)}',
        [*params, *ids],
    ))


def progress_outcomes(learner_ids, *, fetch_all):
    return fetch_all('''
        select distinct kind, passed from "Learner"."learner_progress_entries"
        where learner_id = any(%s)
    ''', [learner_ids])


def latest_progress_weights(
    eligible,
    learner_ids,
    codes,
    *,
    _STRIP_CHARS,
    and_not_excluded,
    connection,
    fetch_all,
):
    predicates, params = [], []
    for row in eligible:
        kind = 'p.kind is null' if row['kind'] is None else 'p.kind = %s'
        if row['kind'] is not None:
            params.append(row['kind'])
        passed = 'null' if row['passed'] is None else ('true' if row['passed'] else 'false')
        predicates.append(f'({kind} and p.passed is {passed})')
    outcome = ' or '.join(predicates) or 'false'
    # Scope to these learners' entries first, then resolve their official KSB
    # links in the staged steps official_progress_link_ctes explains (12.5 s ->
    # ~1.5 s here for a 180-learner programme).
    sql = f'''
        with canonical as materialized (
            select p.id, p.learner_id, p.submitted_at,
                   {progress_component_sql('p')} as component_ref,
                   p.free_course_ref, p.free_component_ref
            from "Learner"."learner_progress_entries" p
            where ({outcome}) and p.learner_id = any(%s) and p.deleted_at is null
        ),
        {official_progress_link_ctes('canonical', filter_deleted=False)}
        select learner_id, ksb_code,
               array_agg(weight order by submitted_at desc nulls last, progress_id desc) as weights
        from (
            select facts.*, row_number() over (
                partition by learner_id, component_key,
                             case when component_key is null then progress_id end, ksb_code
                order by submitted_at desc nulls last, progress_id desc
            ) as attempt_rank
            from (
                select p.learner_id, p.id as progress_id, p.submitted_at, k.ksb_code,
                       nullif(btrim(p.component_ref, %s), '') as component_key,
                       coalesce(max(k.weight), 0) as weight
                from canonical p
                join official k on k.progress_id = p.id
                where k.ksb_code = any(%s)
                group by p.learner_id, p.id, p.submitted_at, p.component_ref, k.ksb_code
            ) facts
        ) attempts
        where attempt_rank = 1
        group by learner_id, ksb_code
    '''
    return fetch_all(sql, [*params, learner_ids, _STRIP_CHARS, codes])

from learner_api.ksb_domain import official_progress_relation
from curriculum_api.catalogue.domain.read_contracts import official_progress_link_ctes, progress_component_sql
