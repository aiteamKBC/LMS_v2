"""Which modules a quiz is placed on, and how many groups that assigns it to.

Moved from quiz_api/views.py unchanged; logs on the views channel as before.
"""
import copy
import logging
from collections import defaultdict

from django.db import DatabaseError, connection
from quiz_api.placement.domain.placement_values import (
    _distinct_assignment_group_count,
    _infer_quiz_component_link_ids,
    _infer_quiz_module_link_ids,
)
from quiz_api.placement.infrastructure.curriculum_schema import (
    _curriculum_column_exists,
    _curriculum_table_exists,
)
from quiz_api.placement.infrastructure.links import (
    _ensure_quiz_component_links_table,
    _ensure_quiz_course_links_table,
    _quiz_component_link_ids,
    _quiz_component_links,
    _quiz_course_link_ids,
    _quiz_course_link_rows,
)
from quiz_api.placement.infrastructure.options import (
    _linked_component_module_ids_for_quiz,
    _merge_quiz_component_options,
    _quiz_module_options,
)

logger = logging.getLogger('quiz_api.views')


def _selected_quiz_module_link_ids(quiz, module_options):
    valid_ids = {str(option["id"]) for option in module_options}
    selected_ids = set(_quiz_course_link_ids(quiz.id)) & valid_ids
    if selected_ids:
        return selected_ids
    return _infer_quiz_module_link_ids(
        quiz,
        module_options,
        preferred_ids=_linked_component_module_ids_for_quiz(quiz),
    ) & valid_ids


def _selected_quiz_module_link_assignments(quiz, module_options):
    option_by_id = {str(option["id"]): option for option in module_options}
    valid_ids = set(option_by_id)
    rows = [
        row
        for row in _quiz_course_link_rows(quiz.id)
        if str(row.get("moduleCatalogueId") or "").strip() in valid_ids
    ]
    if rows:
        assignments = []
        for row in rows:
            module_id = str(row.get("moduleCatalogueId") or "").strip()
            week_id = str(row.get("weekId") or "").strip()
            valid_week_ids = {
                str(week.get("id") or "").strip()
                for week in (option_by_id.get(module_id, {}).get("weeks") or [])
                if str(week.get("id") or "").strip()
            }
            assignments.append({
                "moduleCatalogueId": module_id,
                "weekId": week_id if not valid_week_ids or week_id in valid_week_ids else "",
            })
        return assignments

    selected_ids = sorted(_selected_quiz_module_link_ids(quiz, module_options))
    if len(selected_ids) == 1:
        module_id = selected_ids[0]
        valid_week_ids = {
            str(week.get("id") or "").strip()
            for week in (option_by_id.get(module_id, {}).get("weeks") or [])
            if str(week.get("id") or "").strip()
        }
        if str(quiz.week_id or "").strip() and (
            not valid_week_ids or str(quiz.week_id).strip() in valid_week_ids
        ):
            return [{
                "moduleCatalogueId": module_id,
                "weekId": str(quiz.week_id or "").strip(),
            }]
    return [{"moduleCatalogueId": module_id, "weekId": ""} for module_id in selected_ids]


def _sync_quiz_assignment_count(quiz, *, persist=True):
    try:
        _ensure_quiz_component_links_table()
        _ensure_quiz_course_links_table()
        component_options = _merge_quiz_component_options(quiz)
        valid_component_ids = {str(option["id"]) for option in component_options}
        selected_component_ids = set(_quiz_component_link_ids(quiz.id)) & valid_component_ids
        if not selected_component_ids:
            selected_component_ids = _infer_quiz_component_link_ids(quiz, component_options) & valid_component_ids

        module_options = _quiz_module_options(quiz)
        selected_module_ids = _selected_quiz_module_link_ids(quiz, module_options)
        count = len(selected_module_ids) if selected_module_ids else len(selected_component_ids)
        quiz._linked_group_count = _distinct_assignment_group_count(
            module_options if selected_module_ids else component_options,
            selected_module_ids if selected_module_ids else selected_component_ids,
        )
    except DatabaseError:
        logger.exception("quiz_api _sync_quiz_assignment_count: database read failed")
        raise

    if quiz.linked_courses != count:
        quiz.linked_courses = count
        if persist:
            quiz.save(update_fields=["linked_courses", "updated_at"])
    return quiz


def _sync_quiz_assignment_counts(quizzes, *, persist=True):
    quizzes = list(quizzes)
    if not quizzes:
        return quizzes

    quiz_ids = {str(quiz.id) for quiz in quizzes}
    linked_component_ids = defaultdict(set)
    linked_module_ids = defaultdict(set)
    linked_group_names = defaultdict(set)
    components_table = "components"
    sources = []
    if components_table and _curriculum_column_exists(components_table, "settings_json"):
        sources.append(components_table)
    if _curriculum_table_exists("week_template_components"):
        sources.append("week_template_components")
    for table in sources:
        try:
            for component_id, linked_quiz_id, raw_groups in _quiz_component_links(table):
                if linked_quiz_id in quiz_ids:
                    linked_component_ids[linked_quiz_id].add(str(component_id))
                    if isinstance(raw_groups, list):
                        for name in raw_groups:
                            cleaned = str(name).strip()
                            if cleaned:
                                linked_group_names[linked_quiz_id].add(cleaned.lower())
        except DatabaseError:
            logger.exception("quiz_api _sync_quiz_assignment_counts: database read failed")
            raise

    try:
        _ensure_quiz_component_links_table()
        placeholders = ", ".join(["%s"] * len(quiz_ids))
        with connection.cursor() as cursor:
            cursor.execute(
                f"select quiz_id, component_id from curriculum.quiz_component_links where quiz_id in ({placeholders})",
                list(quiz_ids),
            )
            for quiz_id, component_id in cursor.fetchall():
                linked_component_ids[str(quiz_id)].add(str(component_id))
    except DatabaseError:
        logger.exception("quiz_api _sync_quiz_assignment_counts: database read failed")
        raise

    try:
        _ensure_quiz_course_links_table()
        placeholders = ", ".join(["%s"] * len(quiz_ids))
        with connection.cursor() as cursor:
            cursor.execute(
                f"select quiz_id, module_catalogue_id from curriculum.quiz_course_links where quiz_id in ({placeholders})",
                list(quiz_ids),
            )
            for quiz_id, module_catalogue_id in cursor.fetchall():
                module_id = str(module_catalogue_id or "").strip()
                if module_id:
                    linked_module_ids[str(quiz_id)].add(module_id)
    except DatabaseError:
        logger.exception("quiz_api _sync_quiz_assignment_counts: database read failed")
        raise

    # Quizzes of one programme share the same module options; read them once
    # per programme, and give each quiz its own copy.
    module_options_by_programme = {}
    for quiz in quizzes:
        quiz_id = str(quiz.id)
        count = len(linked_module_ids.get(quiz_id, set())) or len(linked_component_ids.get(quiz_id, set()))
        group_count = len(linked_group_names.get(quiz_id, set()))
        if not count:
            programme_key = (str(quiz.programme_id or "").strip(), str(quiz.programme or "").strip())
            if programme_key not in module_options_by_programme:
                module_options_by_programme[programme_key] = _quiz_module_options(quiz)
            module_options = copy.deepcopy(module_options_by_programme[programme_key])
            inferred_module_ids = _infer_quiz_module_link_ids(quiz, module_options)
            count = len(inferred_module_ids)
            if inferred_module_ids:
                group_count = _distinct_assignment_group_count(module_options, inferred_module_ids)
        quiz._linked_group_count = group_count
        if quiz.linked_courses != count:
            quiz.linked_courses = count
            if persist:
                quiz.save(update_fields=["linked_courses", "updated_at"])
    return quizzes
