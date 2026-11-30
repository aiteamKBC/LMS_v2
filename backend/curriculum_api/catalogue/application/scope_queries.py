"""Resolve catalogue scopes, hydrate their children and preserve scope filtering."""

from curriculum_api.catalogue.application.scope_identity import programme_identifier_looks_exact as _default_programme_identifier_looks_exact
from curriculum_api.catalogue.application.scope_identity import training_row_matches_programme_identifier as _default_training_row_matches_programme_identifier
from curriculum_api.catalogue.domain.hierarchy_values import matches_curriculum_identifier as _default_matches_curriculum_identifier
from curriculum_api.catalogue.domain.programme_identity import programme_identity as _default_programme_identity
from curriculum_api.catalogue.domain.values import clean_str as _default_clean_str
from curriculum_api.catalogue.domain.values import normalise as _default_normalise


def authoring_scope_module_rows(
    scope='',
    identifier='',
    *,
    clean_str=_default_clean_str,
    ensure_module_authoring_tables,
    get_program_config_rows,
    get_training_rows,
    matches_curriculum_identifier=_default_matches_curriculum_identifier,
    module_index_rows,
    normalise=_default_normalise,
    prefetch_authoring_reads,
    program_config_by_id,
    programme_identifier_looks_exact=_default_programme_identifier_looks_exact,
    programme_identity=_default_programme_identity,
    resolve_authoring_catalogue_id,
    resolve_group_row,
    training_index_reads,
    training_row_matches_programme_identifier=_default_training_row_matches_programme_identifier,
    training_row_module_catalogue_id,
):
    """The authoring module rows a scope resolves to, and nothing beneath them.

    The first half of authoring_scope_data(), on its own. A caller that only
    needs to know which modules a scope covers -- programme_identity_candidates()
    reads their programme names -- used to call authoring_scope_data() and throw
    away the weeks, components and KSB mappings it read for them: on a
    programme with ~17k live components that was ~50s of a learner-roster read,
    paid twice per request, to learn a handful of names.

    Not deduplicated: authoring_scope_data() dedupes programme, cohort and group
    scopes by delivery signature using the child rows it reads afterwards, so a
    caller that needs that exact set must still go through it.
    """
    ensure_module_authoring_tables()
    # The shared module index (no ksb_remap_report, which nothing reading a
    # scope's modules looks at): one read per request with the other readers.
    module_rows = module_index_rows()
    ident = clean_str(identifier)
    if scope == 'module':
        resolved = resolve_authoring_catalogue_id(ident) or ident
        module_rows = [row for row in module_rows if clean_str(row.get('module_catalogue_id')) == resolved]
    elif scope == 'programme':
        # Membership is the module's programme_id foreign key, nothing else: no
        # training-row bridge, no name and no title/cohort/group signature.
        module_rows = [
            row for row in module_rows
            if matches_curriculum_identifier(row.get('programme_id'), ident)
        ]
    elif scope == 'cohort':
        # Membership is the module's cohort_id foreign key; a name never places
        # a module.
        module_rows = [
            row for row in module_rows
            if matches_curriculum_identifier(row.get('cohort_id'), ident)
        ]
    elif scope == 'group':
        # Membership is the module's group_id foreign key. The group row is
        # resolved by id only so a legacy-shaped identifier still lands on its
        # canonical id; a group name never places a module.
        group_row = resolve_group_row(ident) or {}
        group_ident = clean_str(group_row.get('group_id')) or ident
        module_rows = [
            row for row in module_rows
            if matches_curriculum_identifier(row.get('group_id'), group_ident)
        ]
    return module_rows


def authoring_scope_data(
    scope='',
    identifier='',
    *,
    stats_only=False,
    mapped_components_only=False,
    authoring_scope_module_rows,
    clean_str,
    dedupe_authoring_module_rows,
    ensure_module_authoring_tables,
    read_scope_children,
    week_scope_module_ids,
):
    """Module/week/component/mapping rows for a scope.

    The component read excludes settings_json for every caller, deliberately:
    each one either feeds ksb_coverage.py (which never reads it) or only counts
    the rows. Programme summary statistics opt into grouped count/weight facts;
    full coverage callers keep their shared detailed column set.

    ``mapped_components_only`` (KSB coverage): the components returned are the
    ones a returned mapping sits on -- all coverage looks up -- and delivery
    deduplication counts every active component in SQL instead of from the
    rows. For the largest programme that is 3,196 rows instead of 27,483.
    Learner impact and achievement need every component and do not pass it.
    """
    if stats_only and scope != 'programme':
        raise ValueError('Stats-only authoring rows require a programme scope.')
    ensure_module_authoring_tables()
    module_rows = authoring_scope_module_rows(scope, identifier)
    ident = clean_str(identifier)

    module_ids = [clean_str(row.get('module_catalogue_id')) for row in module_rows if clean_str(row.get('module_catalogue_id'))]
    if scope == 'week' and ident:
        # A week scope resolves to every module (authoring_scope_module_rows has
        # no week branch), and the week filter below then throws away all but
        # one week's rows -- after reading every module's weeks, components and
        # mappings. Read only the modules that can hold rows of this week: the
        # week's own module and the module of any component placed in it (a
        # mapping is kept through its component, so that covers mappings too).
        owners = week_scope_module_ids(ident)
        module_ids = [module_id for module_id in module_ids if module_id in owners]
    if not module_ids:
        return [], [], [], []

    week_rows, component_rows, mapping_rows, counts = read_scope_children(
        module_ids, stats_only=stats_only, mapped_components_only=mapped_components_only,
    )

    if scope in {'programme', 'cohort', 'group'}:
        module_rows = dedupe_authoring_module_rows(module_rows, mapping_rows, component_rows, week_rows, **({'counts': counts} if counts is not None else {}))
        module_ids = {clean_str(row.get('module_catalogue_id')) for row in module_rows if clean_str(row.get('module_catalogue_id'))}
        week_rows = [row for row in week_rows if clean_str(row.get('module_catalogue_id')) in module_ids]
        component_rows = [row for row in component_rows if clean_str(row.get('module_catalogue_id')) in module_ids]
        mapping_rows = [row for row in mapping_rows if clean_str(row.get('module_catalogue_id')) in module_ids]

    if scope == 'week':
        week_rows = [row for row in week_rows if clean_str(row.get('id')) == ident]
        week_ids = {clean_str(row.get('id')) for row in week_rows}
        component_rows = [row for row in component_rows if clean_str(row.get('week_id')) in week_ids]
        component_ids = {clean_str(row.get('id')) for row in component_rows}
        mapping_rows = [row for row in mapping_rows if clean_str(row.get('week_id')) in week_ids or clean_str(row.get('component_id')) in component_ids]
        module_ids = {clean_str(row.get('module_catalogue_id')) for row in week_rows}
        module_rows = [row for row in module_rows if clean_str(row.get('module_catalogue_id')) in module_ids]
    elif scope == 'component':
        component_rows = [row for row in component_rows if clean_str(row.get('id')) == ident]
        component_ids = {clean_str(row.get('id')) for row in component_rows}
        week_ids = {clean_str(row.get('week_id')) for row in component_rows}
        module_ids = {clean_str(row.get('module_catalogue_id')) for row in component_rows}
        week_rows = [row for row in week_rows if clean_str(row.get('id')) in week_ids]
        module_rows = [row for row in module_rows if clean_str(row.get('module_catalogue_id')) in module_ids]
        mapping_rows = [row for row in mapping_rows if clean_str(row.get('component_id')) in component_ids]

    return module_rows, week_rows, component_rows, mapping_rows
