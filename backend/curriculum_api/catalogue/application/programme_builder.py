"""Construct programme cards using explicitly supplied existing read capabilities.

One card per ``curriculum.programmes`` row. Every figure on it is keyed by
``programme_id``: cohorts, groups, modules and weeks from the authoring tables,
learners from ``"Learner".learners``. Nothing is matched by name and nothing is
derived from delivery ("training") rows -- those are projections of the same
authoring tables, so they could only ever repeat these counts or, keyed by a
name, credit one programme with another's rows.

Owns ordering, visibility and payload construction. Identity selection belongs
to the domain; KSB and count readers remain at the composition boundary; no
Django or views imports, database startup or writer capabilities are introduced
here.
"""
from curriculum_api.reporting.domain.source_values import programme_config_ksb_source
from ..domain.programme_identity import programme_config_identity, unique_program_configs_for_display

from curriculum_api.catalogue.domain.hierarchy_dates import format_created_at as _default_format_created_at
from curriculum_api.catalogue.domain.hierarchy_values import infer_level as _default_infer_level
from curriculum_api.catalogue.domain.hierarchy_values import parse_required_otjh as _default_parse_required_otjh
from curriculum_api.catalogue.domain.values import clean_str as _default_clean_str
from curriculum_api.catalogue.domain.values import format_date as _default_format_date
from curriculum_api.catalogue.domain.values import normalise as _default_normalise
from curriculum_api.catalogue.domain.values import parse_int as _default_parse_int

_DEFAULT_COLOUR = '#6941c6'


def _no_structure():
    return {'cohorts': 0, 'groups': 0, 'modules': 0, 'weeks': 0}


def build_programmes(
    program_configs,
    include_config_only=False,
    only_stats_for_ids=None,
    *,
    include_learner_counts=True,
    include_structure_counts=True,
    structure_counts=None,
    learner_counts=None,
    _programme_ksb_stats,
    active_learner_programme_counts,
    applied_standard_name,
    applied_standard_required_codes,
    authoring_programme_structure_counts,
    clean_str=_default_clean_str,
    format_created_at=_default_format_created_at,
    format_date=_default_format_date,
    infer_level=_default_infer_level,
    is_archived_program_config,
    normalise=_default_normalise,
    parse_int=_default_parse_int,
    parse_required_otjh=_default_parse_required_otjh,
    programme_config_status,
):
    """The programme cards, in the saved display order.

    ``structure_counts`` / ``learner_counts`` are the ``(by_programme_id, ...)``
    pairs the shared readers return; only the id bucket is read. A programme
    with no authoring rows owns none, so it shows zeros -- true zeros, not a
    fallback.
    """
    if structure_counts is None:
        structure_counts = authoring_programme_structure_counts() if include_structure_counts else ({}, {})
    if learner_counts is None:
        learner_counts = active_learner_programme_counts() if include_learner_counts else ({}, {})
    structure_by_id, learners_by_id = structure_counts[0], learner_counts[0]
    standard_codes = {}

    display_configs = unique_program_configs_for_display(
        program_configs, normalise=normalise, clean_str=clean_str, parse_int=parse_int,
        is_archived_program_config=is_archived_program_config,
    )
    programmes = []
    for config in display_configs:
        source_id = programme_config_identity(config, clean_str=clean_str)
        if not source_id:
            continue
        config_archived = is_archived_program_config(config)
        # An archived programme is hidden from the operational list;
        # include_config_only is the caller asking for archived records too.
        if config_archived and not include_config_only:
            continue
        programme_status = 'archived' if config_archived else programme_config_status(config)
        if programme_status == 'draft' and not include_config_only:
            continue
        name = clean_str(config.get('name')) or source_id
        # The programme's standard_ref/standard_version pair is its only KSB
        # source. No standard, no required codes.
        required_ksb_codes = applied_standard_required_codes(config, standard_codes) or []
        # programmes.sub/standard/structure_type were dropped. The standard
        # names the applied standard, falling back to the programme name; every
        # programme is 'scheduled'.
        standard = applied_standard_name(config, standard_codes) or name
        level = config.get('level') or infer_level(standard) or infer_level(name)
        structure = structure_by_id.get(source_id) or _no_structure()
        source_type, standard_id = programme_config_ksb_source(config)

        programmes.append({
            'id': source_id,
            'sourceId': source_id,
            'name': name,
            'standard': standard,
            'level': level,
            'status': programme_status,
            'isArchived': config_archived,
            'isActive': not config_archived,
            'modules': structure['modules'],
            'groups': structure['groups'],
            'weeks': structure['weeks'],
            **_programme_ksb_stats(source_id, required_ksb_codes, only_stats_for_ids),
            'ksbTotal': len(required_ksb_codes),
            # Every learner whose profile names this programme, in any status.
            'learners': learners_by_id.get(source_id, 0),
            'cohorts': structure['cohorts'],
            'lastUpdated': format_date(config.get('updated_at') or config.get('created_at')),
            # When the record was first written, for a "recently added" sort. Blank
            # for rows predating the column, which sort last rather than first.
            'createdAt': format_created_at(config.get('created_at')),
            'owner': config.get('owner') or config.get('created_by') or '',
            'color': config.get('color') or _DEFAULT_COLOUR,
            'description': config.get('description') or '',
            'structureType': 'scheduled',
            'ksbProfileSourceId': f'{source_type}:{standard_id}' if standard_id else '',
            'requiredOtjh': parse_required_otjh(config.get('required_otjh')),
            # Always 0: no table records free components per programme. The
            # field stays because the frontend type declares it
            # (CurriculumProgramme.freeComponents).
            'freeComponents': 0,
            # The card's place in the hand-picked order. Reading it back is what
            # lets the grid tell a saved order from the alphabetical fallback.
            'displayOrder': parse_int(config.get('display_order'), 0),
        })
    return programmes
