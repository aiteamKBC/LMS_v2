"""Concrete catalogue application operations; dependencies supplied by outer adapters."""


def build_home_summary(
    visibility,
    *,
    force=False,
    apply_authoring_facts,
    build_curriculum_payload_from_rows,
    curriculum_read_scope,
    enrich_modules_with_authoring,
    enrich_programmes_with_module_counts,
    home_programmes_need_enrichment,
    home_source_rows,
    project_home
):
    with curriculum_read_scope():
        rows, delivery = home_source_rows(visibility)
        overview = build_curriculum_payload_from_rows(
            rows, visibility, compact=True, home_summary=True, delivery_source=delivery,
        )
        # Idempotent: the payload builder applies the same facts once views.py
        # passes rows['ksb_counts'] through; until then this call does it.
        apply_authoring_facts(overview['modules'], rows['authoring_modules'], rows.get('ksb_counts'))
        if not home_programmes_need_enrichment(
            overview, rows['authoring_modules'], rows['program_configs'], include_archived=visibility == 'all',
        ):
            return project_home(overview, overview['programmes'])
        # Programme enrichment can introduce module-only programmes. Preserve
        # those identities, but do not load component bodies or KSB mappings.
        modules = enrich_modules_with_authoring(
            overview['modules'], include_programme_deleted=visibility == 'all', include_content=False,
        )
        programmes = enrich_programmes_with_module_counts(
            overview['programmes'], modules, modules_enriched=True, include_archived=visibility == 'all',
            # Home derives its counts from overview and only needs programme
            # identities/source metadata, including module-only programmes.
            include_structure_counts=False,
        )
        return project_home(overview, programmes)


def build_programme_list(
    visibility,
    *,
    force=False,
    authoring_programme_structure_counts,
    build_programmes,
    curriculum_read_scope,
    programme_list_learner_counts,
    programme_list_sources
):
    """The Programmes page list: one card per curriculum.programmes row.

    Counts come from the authoring tables and learners from Learner.learners,
    all by programme_id. There is no second path: the overview rebuild this used
    to fall back to built "module-only" cards from module programme names, which
    on the normalised schema can only invent cards, never find a real one (every
    module, group and cohort carries a programme_id foreign key).
    """
    with curriculum_read_scope():
        source = programme_list_sources()
        return build_programmes(
            source['program_configs'], include_config_only=visibility == 'all',
            only_stats_for_ids=frozenset(),
            structure_counts=authoring_programme_structure_counts(source=source),
            learner_counts=programme_list_learner_counts(source),
        )
