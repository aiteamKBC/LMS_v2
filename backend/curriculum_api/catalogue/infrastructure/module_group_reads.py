"""One narrow canonical read for the group placement of the cached module list."""


def read_module_groups(ids):
    from .authoring_runtime import authoring_fetch_all
    from .database_reads import AUTHORING_MODULES_TABLE, curriculum_in_clause

    from curriculum_api.catalogue.application.read_errors import CatalogueReadUnavailable

    clause, params = curriculum_in_clause('module_catalogue_id', ids)
    # authoring_select_sql derives group_name from curriculum.groups by group_id,
    # and tutor_name is attached from curriculum.tutors by tutor_id; neither a
    # stored label nor the long-lived catalogue payload is authoritative.
    try:
        return authoring_fetch_all(
            AUTHORING_MODULES_TABLE, clause, params, ensure_tables=False,
            columns=('module_catalogue_id', 'group_id', 'group_name', 'tutor_id', 'tutor_name'),
        )
    except Exception as exc:
        # The cached cards are never served with a placement nobody could check.
        raise CatalogueReadUnavailable('Module catalogue is unavailable. Please retry.') from exc
