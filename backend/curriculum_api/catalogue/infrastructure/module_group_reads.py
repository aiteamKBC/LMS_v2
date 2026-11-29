"""One narrow canonical read for the group placement of the cached module list."""


def read_module_groups(ids):
    from .authoring_runtime import authoring_fetch_all
    from .database_reads import AUTHORING_MODULES_TABLE, curriculum_in_clause

    clause, params = curriculum_in_clause('module_catalogue_id', ids)
    # authoring_select_sql derives group_name from curriculum.groups by group_id;
    # neither a stored label nor the long-lived catalogue payload is authoritative.
    return authoring_fetch_all(
        AUTHORING_MODULES_TABLE, clause, params, ensure_tables=False,
        columns=('module_catalogue_id', 'group_id', 'group_name'),
    )
