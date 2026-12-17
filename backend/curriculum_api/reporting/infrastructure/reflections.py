"""Reflection metadata and SQL reads; no identity inference or projection rules."""

from curriculum_api.catalogue.domain.read_contracts import progress_component_sql


def reflection_columns(*, connection, learner_schema_columns, learner_schema_table_exists):
    if connection.vendor != 'postgresql' or not learner_schema_table_exists('learning_reflection_submissions'):
        return None
    columns = learner_schema_columns('learning_reflection_submissions')
    if 'ksb_weights' not in columns:
        return None
    # Without the progress link there is no sound way to attach a reflection to
    # a Curriculum learner, and guessing from `learner_id` is the defect this
    # replaced. Report nothing rather than something wrong.
    if 'progress_entry_id' not in columns or not learner_schema_table_exists('learner_progress_entries'):
        return None
    return columns


def reflection_rows(profile_ids, scoped_component_ids, columns, *, connection, logger, quote_ident, rows_as_dicts):
    select_columns = ['progress_entry_id', 'ksb_weights']
    for optional in (
        'id', 'learner_kind', 'learner_id', 'learner_name', 'programme_name',
        'activity_type', 'activity_id', 'activity_title', 'module_title',
        'week_title', 'planned_otjh', 'status', 'learning_reflection',
        'submitted_at', 'date_completed', 'actual_time_hours', 'quality_score',
        'component_ref',
    ):
        if optional in columns and optional not in select_columns:
            select_columns.append(optional)
    # The reflection's own view of which component it is about, used only to
    # scope the unlinked-reflection report. Exact curriculum ids, never titles.
    reflection_component_parts = [
        f'r.{quote_ident(column)}'
        for column in ('component_ref', 'activity_id')
        if column in columns
    ]
    reflection_component_sql = (
        f'coalesce({", ".join(reflection_component_parts)})'
        if len(reflection_component_parts) > 1
        else (reflection_component_parts[0] if reflection_component_parts else 'null')
    )
    select_sql = ', '.join(f'r.{quote_ident(column)}' for column in select_columns)
    # Everything below comes from the progress row the reflection points at, or
    # from the component that row is tied to: the learner it belongs to, the
    # outcome the completion rule needs, and the expected OTJH.
    select_sql += (
        ', pe.learner_id as progress_learner_id'
        ', pe.kind as progress_kind'
        ', pe.passed as progress_passed'
        f', {progress_component_sql("pe")} as progress_component_ref'
        # Titles resolve live through the component FK chain (component ->
        # week -> module); the label stamped on the progress row is only the
        # fallback for an entry whose component no longer resolves.
        ", coalesce(nullif(c.title, ''), pe.component_title) as progress_component_title"
        ', pe.component_type as progress_component_type'
        ", coalesce(nullif(btrim(m.title), ''), pe.module_title) as progress_module_title"
        ", coalesce(nullif(btrim(w.title), ''), pe.week_title) as progress_week_title"
        ', pe.expected_otjh as progress_expected_otjh'
        ', pe.submitted_at as progress_submitted_at'
        ', c.expected_otjh as component_expected_otjh'
        ', c.title as component_title'
    )
    join_sql = (
        ' left join "Learner"."learner_progress_entries" pe'
        f' on pe.id = r.{quote_ident("progress_entry_id")}'
        ' left join curriculum.components c'
        f' on c.id = coalesce({progress_component_sql("pe")}, {reflection_component_sql})'
        ' left join curriculum.weeks w on w.id = c.week_id'
        ' left join curriculum.modules m'
        ' on m.module_catalogue_id = coalesce(c.module_catalogue_id, w.module_catalogue_id)'
    )
    where_parts = []
    params = []
    # Set when the unlinked reflections are matched to the scope here, below.
    unlinked_component_ids = None
    if profile_ids:
        where_parts.append('pe.learner_id::text = any(%s)')
        params.append(list(profile_ids))
    if scoped_component_ids and reflection_component_parts:
        if len(scoped_component_ids) > 1000:
            # A programme's ~27k component ids were ~0.9 MB of query text on
            # every read (8-13 s from a remote client) only to pick out the few
            # hundred reflections with no progress link. Read those and match
            # them to the scope below: the same rows, in the same order.
            unlinked_component_ids = set(scoped_component_ids)
            where_parts.append(f'r.{quote_ident("progress_entry_id")} is null')
        else:
            where_parts.append(
                f'(r.{quote_ident("progress_entry_id")} is null'
                f' and {reflection_component_sql} = any(%s))'
            )
            params.append(list(scoped_component_ids))
    if not where_parts:
        return []
    order_column = 'submitted_at' if 'submitted_at' in columns else ('id' if 'id' in columns else '')
    order_sql = f' order by r.{quote_ident(order_column)} desc' if order_column else ''
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                f'''
                select {select_sql}
                from "Learner"."learning_reflection_submissions" r
                {join_sql}
                where {' or '.join(where_parts)}
                {order_sql}
                ''',
                params,
            )
            rows = rows_as_dicts(cursor)
    except Exception as exc:
        logger.warning('Could not load learning reflection KSB consumption: %s', exc)
        return None
    if unlinked_component_ids is not None:
        # A linked row is here because its learner is; an unlinked one only if
        # coalesce(component_ref, activity_id) is a scope component, as in SQL.
        reflection_component_columns = [column for column in ('component_ref', 'activity_id') if column in columns]
        rows = [
            row for row in rows
            if row.get('progress_entry_id') is not None
            or next(
                (row.get(column) for column in reflection_component_columns if row.get(column) is not None),
                None,
            ) in unlinked_component_ids
        ]
    return rows
