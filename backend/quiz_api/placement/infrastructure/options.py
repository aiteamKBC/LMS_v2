"""The modules, weeks and components a quiz can be placed on, read from the curriculum.

Moved from quiz_api/views.py unchanged; logs on the views channel as before.
"""
import json
import logging

from curriculum_api.canonical_read_sql import current_status_sql
from django.db import DatabaseError, connection
from quiz_api.placement.domain.placement_values import _format_module_week_label
from quiz_api.placement.infrastructure.curriculum_schema import (
    _curriculum_column_exists,
    _curriculum_table_exists,
    _curriculum_table_name,
    _quote_ident,
)
from quiz_api.placement.infrastructure.links import _ensure_quiz_component_links_table

logger = logging.getLogger('quiz_api.views')


def _quiz_module_week_options(module_ids):
    module_ids = sorted({str(module_id or "").strip() for module_id in (module_ids or []) if str(module_id or "").strip()})
    weeks_table = "weeks"
    if not weeks_table or not module_ids or not _curriculum_column_exists(weeks_table, "module_catalogue_id"):
        return {}

    def column_sql(table, alias, column, fallback):
        return f"{alias}.{_quote_ident(column)}" if _curriculum_column_exists(table, column) else fallback

    title_sql = column_sql(weeks_table, "w", "title", "''")
    week_number_sql = column_sql(weeks_table, "w", "week_number", "null")
    display_order_sql = column_sql(weeks_table, "w", "display_order", week_number_sql)
    try:
        with connection.cursor() as cursor:
            placeholders = ", ".join(["%s"] * len(module_ids))
            cursor.execute(
                f"""
                select
                  w.id,
                  w.module_catalogue_id,
                  coalesce({title_sql}, '') as week_title,
                  {week_number_sql} as week_number,
                  {display_order_sql} as display_order
                from {_curriculum_table_name(weeks_table)} w
                where coalesce(trim(w.module_catalogue_id), '') <> ''
                  and w.module_catalogue_id in ({placeholders})
                order by w.module_catalogue_id, coalesce({display_order_sql}, 0), coalesce({week_number_sql}, 0), w.id
                """,
                module_ids,
            )
            rows = cursor.fetchall()
    except DatabaseError:
        logger.exception("quiz_api _quiz_module_week_options: database read failed")
        raise

    options_by_module = {}
    for week_id, module_id, week_title, week_number, _display_order in rows:
        module_key = str(module_id or "").strip()
        week_key = str(week_id or "").strip()
        if not module_key or not week_key:
            continue
        options_by_module.setdefault(module_key, []).append({
            "id": week_key,
            "label": _format_module_week_label(week_title, week_number),
        })
    return options_by_module


def _quiz_module_options(quiz, include_all_programmes=False):
    programme_id = str(quiz.programme_id or "").strip()
    programme = str(quiz.programme or "").strip()
    modules_table = "modules"
    if not modules_table or not _curriculum_column_exists(modules_table, "module_catalogue_id"):
        return []

    def column_sql(table, alias, column, fallback="''"):
        return f"{alias}.{_quote_ident(column)}" if _curriculum_column_exists(table, column) else fallback

    title_sql = column_sql(modules_table, "m", "title", "m.module_catalogue_id")
    programme_id_sql = column_sql(modules_table, "m", "programme_id", "''")
    programme_name_sql = "coalesce(p.name, '')"
    cohort_sql = "coalesce(co.cohort_name, '')"
    group_sql = "coalesce(g.group_name, '')"
    start_date_sql = column_sql(modules_table, "m", "start_date", "null")
    clauses = [
        "coalesce(trim(m.module_catalogue_id), '') <> ''",
        f"coalesce(trim(coalesce(nullif({title_sql}, ''), m.module_catalogue_id)), '') <> ''",
        current_status_sql("m"),
    ]
    params = []
    if (programme_id or programme) and not include_all_programmes:
        programme_clauses = []
        if programme_id:
            programme_clauses.extend([
                f"lower({programme_id_sql}) = lower(%s)",
                f"lower({programme_name_sql}) = lower(%s)",
            ])
            params.extend([programme_id, programme_id])
        if programme:
            programme_clauses.extend([
                f"lower({programme_name_sql}) = lower(%s)",
                f"lower(%s) like lower({programme_name_sql}) || ' %%'",
                f"lower({programme_id_sql}) = lower(%s)",
            ])
            params.extend([programme, programme, programme])
        if programme_clauses:
            clauses.append(f"({' or '.join(programme_clauses)})")

    where_sql = " and ".join(clauses)
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                select
                  m.module_catalogue_id,
                  coalesce(nullif({title_sql}, ''), m.module_catalogue_id) as module_title,
                  coalesce(nullif({programme_name_sql}, ''), nullif({programme_id_sql}, ''), 'Unassigned programme') as programme_name,
                  coalesce(nullif({programme_id_sql}, ''), nullif({programme_name_sql}, ''), '') as programme_id,
                  coalesce({cohort_sql}, '') as cohort_name,
                  coalesce({group_sql}, '') as group_name,
                  {start_date_sql} as start_date
                from {_curriculum_table_name(modules_table)} m
                left join curriculum.programmes p on p.programme_id = m.programme_id
                left join curriculum.cohorts co on co.cohort_id = m.cohort_id
                left join curriculum.groups g on g.group_id = m.group_id
                where {where_sql}
                order by programme_name, module_title, cohort_name, m.module_catalogue_id
                """
                ,
                params,
            )
            rows = cursor.fetchall()
    except DatabaseError:
        logger.exception("quiz_api _quiz_module_options: database read failed")
        raise

    weeks_by_module = _quiz_module_week_options(module_catalogue_id for module_catalogue_id, *_rest in rows)
    options = []
    seen = set()
    for module_catalogue_id, module_title, programme_name, option_programme_id, cohort_name, group_name, start_date in rows:
        module_id = str(module_catalogue_id or "").strip()
        if not module_id or module_id in seen:
            continue
        seen.add(module_id)
        label_parts = [module_title or module_id]
        if cohort_name:
            label_parts.append(str(cohort_name))
        if start_date:
            label_parts.append(str(start_date))
        options.append({
            "id": module_id,
            "moduleCatalogueId": module_id,
            "label": " - ".join(part for part in label_parts if part),
            "programme": str(programme_name or programme or ""),
            "programmeId": str(option_programme_id or ""),
            "module": str(module_title or module_id),
            "cohort": str(cohort_name or ""),
            "group": str(group_name or ""),
            "groups": [str(group_name).strip()] if str(group_name or "").strip() else [],
            "startDate": str(start_date or ""),
            "component": "",
            "componentType": "quiz",
            "week": "",
            "weekId": "",
            "weeks": weeks_by_module.get(module_id, []),
            "source": "module-assignment",
            "selected": False,
        })
    return options


def _linked_component_module_ids_for_quiz(quiz):
    module_ids = set()
    for option in _merge_quiz_component_options(quiz):
        if str(option.get("linkedQuizId") or "").strip() != str(quiz.id):
            continue
        module_id = str(option.get("moduleCatalogueId") or "").strip()
        if module_id:
            module_ids.add(module_id)

    components_table = "components"
    if not components_table or not _curriculum_column_exists(components_table, "module_catalogue_id"):
        return module_ids

    try:
        _ensure_quiz_component_links_table()
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                select distinct c.module_catalogue_id
                from curriculum.quiz_component_links qcl
                join {_curriculum_table_name(components_table)} c
                  on c.id = qcl.component_id
                where qcl.quiz_id = %s
                  and coalesce(trim(c.module_catalogue_id), '') <> ''
                """,
                [quiz.id],
            )
            module_ids.update(str(row[0] or "").strip() for row in cursor.fetchall() if str(row[0] or "").strip())
    except DatabaseError:
        logger.exception("quiz_api _linked_component_module_ids_for_quiz: database read failed")
        raise

    return module_ids


def _quiz_component_options(quiz):
    programme_id = str(quiz.programme_id or "").strip()
    programme = str(quiz.programme or "").strip()
    module = str(quiz.module or "").strip()
    components_table = "components"
    modules_table = "modules"
    weeks_table = "weeks"
    if not components_table or not modules_table:
        return []

    def column_sql(table, alias, column, fallback="''"):
        return f"{alias}.{_quote_ident(column)}" if _curriculum_column_exists(table, column) else fallback

    component_type_sql = column_sql(components_table, "c", "type", "'quiz'")
    clauses = [
        f"lower(coalesce({component_type_sql}, '')) in ('quiz', 'checkpoint')",
        current_status_sql("c"),
        current_status_sql("m"),
    ]
    params = []
    if programme_id or programme:
        programme_clauses = []
        if programme_id:
            if _curriculum_column_exists(modules_table, "programme_id"):
                programme_clauses.append("lower(m.programme_id) = lower(%s)")
                params.append(programme_id)
            programme_clauses.append("lower(coalesce(p.name, '')) = lower(%s)")
            params.append(programme_id)
        if programme:
            programme_clauses.extend([
                "lower(coalesce(p.name, '')) = lower(%s)",
                "lower(%s) like lower(coalesce(p.name, '')) || ' %%'",
            ])
            params.extend([programme, programme])
            if _curriculum_column_exists(modules_table, "programme_id"):
                programme_clauses.append("lower(m.programme_id) = lower(%s)")
                params.append(programme)
        if programme_clauses:
            clauses.append(f"({' or '.join(programme_clauses)})")
    elif module and _curriculum_column_exists(modules_table, "title"):
        clauses.append("(lower(m.title) = lower(%s) or lower(%s) like ('%%' || lower(m.title) || '%%'))")
        params.extend([module, module])

    where_sql = " and ".join(clauses)
    weeks_join = (
        f"left join {_curriculum_table_name(weeks_table)} w "
        f"on w.id = c.week_id and {current_status_sql('w')}"
        if weeks_table
        else "left join (select null::varchar as id, null::integer as week_number) w on false"
    )
    week_number_sql = column_sql(weeks_table, "w", "week_number", "null") if weeks_table else "null"
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                select
                  c.id,
                  {column_sql(components_table, "c", "title", "'Untitled quiz component'")} as component_title,
                  {column_sql(components_table, "c", "type", "'quiz'")} as component_type,
                  {column_sql(components_table, "c", "week_id")} as week_id,
                  {column_sql(components_table, "c", "module_catalogue_id")} as module_catalogue_id,
                  {column_sql(components_table, "c", "settings_json", "'{}'")} as settings_json,
                  {column_sql(modules_table, "m", "title", "'Module'")} as module_title,
                  {column_sql(modules_table, "m", "programme_id")} as programme_id,
                  coalesce(p.name, '') as programme_name,
                  coalesce(co.cohort_name, '') as cohort_name,
                  coalesce(g.group_name, '') as group_name,
                  {week_number_sql} as week_number
                from {_curriculum_table_name(components_table)} c
                join {_curriculum_table_name(modules_table)} m
                  on m.module_catalogue_id = c.module_catalogue_id
                left join curriculum.programmes p on p.programme_id = m.programme_id
                left join curriculum.cohorts co on co.cohort_id = m.cohort_id
                left join curriculum.groups g on g.group_id = m.group_id
                {weeks_join}
                where {where_sql}
                order by module_title, week_number nulls last, component_title, c.id
                """,
                params,
            )
            rows = cursor.fetchall()
    except DatabaseError:
        logger.exception("quiz_api _quiz_component_options: database read failed")
        raise

    options = []
    for component_id, title, component_type, week_id, module_catalogue_id, settings_json, module_title, component_programme_id, programme_name, cohort_name, group_name, week_number in rows:
        component_id = str(component_id or "")
        if isinstance(settings_json, str):
            try:
                settings_json = json.loads(settings_json or "{}")
            except json.JSONDecodeError:
                settings_json = {}
        if not isinstance(settings_json, dict):
            settings_json = {}
        title = title or "Untitled quiz component"
        module_title = module_title or module or "Module"
        week_label = f"Week {week_number}" if week_number else ""
        label_parts = [module_title, week_label, title]
        context_parts = [part for part in (programme_name or component_programme_id, cohort_name, group_name) if part]
        # Delivery groups the author assigned to this quiz component in the Week
        # / Module Builder (stored on the component's own settings). These are
        # what the Quiz Workspace popup surfaces; fall back to the module-level
        # group only when no explicit assignment was made.
        raw_group_names = settings_json.get("selectedGroupNames")
        assigned_groups = (
            [str(name).strip() for name in raw_group_names if str(name).strip()]
            if isinstance(raw_group_names, list)
            else []
        )
        options.append({
            "id": component_id,
            "componentId": component_id,
            "label": " - ".join(part for part in label_parts if part),
            "programme": programme_name or component_programme_id or programme,
            "programmeId": component_programme_id or "",
            "module": module_title,
            "moduleCatalogueId": module_catalogue_id or "",
            "component": title,
            "componentType": component_type or "quiz",
            "linkedQuizId": str(settings_json.get("linkedQuizId") or ""),
            "weekId": week_id or "",
            "week": week_number or "",
            "cohort": cohort_name or "",
            "group": group_name or "",
            "groups": assigned_groups,
            "source": "module",
            "startDate": "",
            "context": " - ".join(context_parts),
        })
    return options


def _quiz_week_template_options(quiz):
    """Quiz/checkpoint components inside Week Builder templates that link to this
    quiz. These live in their own ``week_template_components`` table (separate
    from module authoring), so the module-scoped lookup above never sees them —
    a quiz used only in a (free or paid) week template would otherwise read as
    "not linked". Matched purely by the explicit ``linkedQuizId`` the Week
    Builder stores; free templates carry no programme/module/cohort scope."""
    if not _curriculum_table_exists("week_template_components"):
        return []
    quiz_id = str(quiz.id)
    has_templates = _curriculum_table_exists("week_templates")
    try:
        with connection.cursor() as cursor:
            if has_templates:
                cursor.execute(
                    """
                    select c.id, c.title, c.type, c.settings_json,
                           t.title, t.programme_name, t.course_type, t.group_name, t.module_catalogue_id
                    from curriculum."week_template_components" c
                    left join curriculum."week_templates" t on t.id = c.week_template_id
                    where lower(coalesce(c.type, '')) in ('quiz', 'checkpoint')
                    """
                )
            else:
                cursor.execute(
                    """
                    select id, title, type, settings_json,
                           null, null, null, null, null
                    from curriculum."week_template_components"
                    where lower(coalesce(type, '')) in ('quiz', 'checkpoint')
                    """
                )
            rows = cursor.fetchall()
    except DatabaseError:
        logger.exception("quiz_api _quiz_week_template_options: database read failed")
        raise

    options = []
    for component_id, title, component_type, settings_json, template_title, programme_name, course_type, group_name, module_catalogue_id in rows:
        component_id = str(component_id or "")
        if isinstance(settings_json, str):
            try:
                settings_json = json.loads(settings_json or "{}")
            except json.JSONDecodeError:
                settings_json = {}
        if not isinstance(settings_json, dict):
            settings_json = {}
        if str(settings_json.get("linkedQuizId") or "").strip() != quiz_id:
            continue
        raw_group_names = settings_json.get("selectedGroupNames")
        assigned_groups = (
            [str(name).strip() for name in raw_group_names if str(name).strip()]
            if isinstance(raw_group_names, list)
            else []
        )
        title = title or "Quiz component"
        is_free = str(course_type or "").strip().lower() == "free"
        template_label = template_title or "Week template"
        programme = programme_name or ("Free course" if is_free else "")
        options.append({
            "id": component_id,
            "componentId": component_id,
            "label": " - ".join(part for part in (template_label, title) if part),
            "programme": programme,
            "programmeId": "",
            "module": template_label,
            "moduleCatalogueId": module_catalogue_id or "",
            "component": title,
            "componentType": component_type or "quiz",
            "linkedQuizId": quiz_id,
            "weekId": "",
            "week": "",
            "cohort": "",
            "group": group_name or "",
            "groups": assigned_groups,
            "source": "week-template",
            "startDate": "",
            "context": template_label,
        })
    return options


def _merge_quiz_component_options(quiz):
    """Module-authoring components + Week Builder template components, deduped by
    id (module ids and template ids don't overlap in practice, but guard anyway)."""
    merged = {}
    for option in _quiz_component_options(quiz) + _quiz_week_template_options(quiz):
        merged.setdefault(str(option["id"]), option)
    return list(merged.values())
