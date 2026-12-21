"""Read and replace where a quiz is placed (modules and components).

Moved from quiz_api/views.py unchanged; views re-exports it.
"""
import json
import logging

from django.db import connection, transaction
from django.http import Http404, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from quiz_api.answer_keys import quiz_publication_error
from quiz_api.models import QuizPackage, QuizQuestion
from quiz_api.placement.application.assignment_counts import _selected_quiz_module_link_assignments
from quiz_api.placement.domain.placement_values import _distinct_assignment_group_count
from quiz_api.placement.infrastructure.curriculum_schema import _curriculum_table_name
from quiz_api.placement.infrastructure.links import (
    _ensure_quiz_component_links_table,
    _ensure_quiz_course_links_table,
)
from quiz_api.placement.infrastructure.options import _quiz_module_options
from quiz_api.placement.infrastructure.programmes import (
    _authoring_programme_map,
    _match_programme_catalogue_id,
)
from quiz_api.question_editor import question_key_payload as _question_key_payload
from quiz_api.question_editor import require_quizzes_table as _ensure_quiz_assessment_type_column
from quiz_api.quiz_payloads import serialize_quiz as _serialize_quiz

logger = logging.getLogger('quiz_api.views')


@csrf_exempt
@require_http_methods(["GET", "PATCH"])
def quiz_course_links(request, pk):
    _ensure_quiz_assessment_type_column()
    try:
        quiz = QuizPackage.objects.get(pk=pk)
    except QuizPackage.DoesNotExist:
        raise Http404

    if request.method == "PATCH" and quiz.free_course_week_id:
        return JsonResponse({
            "error": "Canonical Free Course quiz ownership cannot be changed through Programme links.",
            "code": "canonical_free_course_quiz_endpoint_required",
        }, status=409)

    try:
        _ensure_quiz_course_links_table()
        _ensure_quiz_component_links_table()
    except Exception:
        logger.exception("quiz_course_links: link tables are not available")
        return JsonResponse({"error": "The quiz link tables are not available. Contact an administrator."}, status=500)

    programme = quiz.programme or _authoring_programme_map([quiz.programme_id]).get(str(quiz.programme_id or "").strip(), "")
    module_options = _quiz_module_options(quiz, include_all_programmes=True)
    if request.method == "PATCH":
        try:
            payload = json.loads(request.body or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON body"}, status=400)

        requested_assignments = payload.get("moduleAssignments")
        if requested_assignments is not None and not isinstance(requested_assignments, list):
            return JsonResponse({"error": "moduleAssignments must be a list"}, status=400)

        requested_module_ids = payload.get("moduleCatalogueIds")
        if requested_module_ids is None:
            requested_module_ids = payload.get("componentIds")
        if requested_module_ids is None:
            requested_module_ids = payload.get("courseIds")
        if requested_module_ids is None:
            requested_module_ids = payload.get("trainingPlanIds", [])
        if not isinstance(requested_module_ids, list):
            return JsonResponse({"error": "moduleCatalogueIds must be a list"}, status=400)

        requested_programme_id = str(payload.get("programmeId") or "").strip()
        requested_programme_name = str(payload.get("programmeName") or "").strip()

        valid_ids = {str(course["id"]) for course in module_options}
        selected_option_map = {str(course["id"]): course for course in module_options}
        week_ids_by_module = {
            str(course["id"]): {
                str(week.get("id") or "").strip()
                for week in (course.get("weeks") or [])
                if str(week.get("id") or "").strip()
            }
            for course in module_options
        }
        programme_name_map = {
            str(course.get("programmeId") or "").strip(): str(course.get("programme") or "").strip()
            for course in module_options
            if str(course.get("programmeId") or "").strip()
        }
        selected_assignments = []
        selected_assignment_map = {}
        if requested_assignments is not None:
            for item in requested_assignments:
                if not isinstance(item, dict):
                    return JsonResponse({"error": "Each module assignment must be an object"}, status=400)
                module_id = str(
                    item.get("moduleCatalogueId")
                    or item.get("moduleId")
                    or item.get("id")
                    or ""
                ).strip()
                week_id = str(item.get("weekId") or "").strip()
                if module_id in valid_ids and module_id not in selected_assignment_map:
                    selected_assignment_map[module_id] = {
                        "moduleCatalogueId": module_id,
                        "weekId": week_id,
                    }
        else:
            for raw_id in requested_module_ids:
                module_id = str(raw_id or "").strip()
                if module_id in valid_ids and module_id not in selected_assignment_map:
                    selected_assignment_map[module_id] = {
                        "moduleCatalogueId": module_id,
                        "weekId": "",
                    }
        selected_assignments = list(selected_assignment_map.values())
        selected_ids = [assignment["moduleCatalogueId"] for assignment in selected_assignments]

        if selected_ids:
            requested_programme_id = str(selected_option_map.get(selected_ids[0], {}).get("programmeId") or requested_programme_id).strip()
            requested_programme_name = str(selected_option_map.get(selected_ids[0], {}).get("programme") or requested_programme_name).strip()
        elif requested_programme_id and not requested_programme_name:
            requested_programme_name = programme_name_map.get(requested_programme_id, "")

        valid_programme_ids = {programme_id for programme_id in programme_name_map if programme_id}
        if requested_programme_id and requested_programme_id not in valid_programme_ids:
            return JsonResponse({"error": "programmeId is not valid for the available module catalogue"}, status=400)

        for assignment in selected_assignments:
            module_id = assignment["moduleCatalogueId"]
            selected_week_id = assignment["weekId"]
            valid_week_ids = week_ids_by_module.get(module_id, set())
            if selected_week_id and selected_week_id not in valid_week_ids:
                return JsonResponse({"error": "One or more selected weeks are not valid for the chosen module."}, status=400)
            if valid_week_ids and not selected_week_id:
                module_name = str(selected_option_map.get(module_id, {}).get("module") or module_id).strip()
                return JsonResponse({"error": f"Select a delivery week for {module_name} before saving."}, status=400)

        with transaction.atomic():
            quiz = QuizPackage.objects.select_for_update().get(pk=pk)
            if selected_ids and quiz.package_type != "scorm":
                active = QuizQuestion.objects.filter(quiz_id=quiz.id, is_archived=False).prefetch_related("answers")
                error = quiz_publication_error([_question_key_payload(question) for question in active])
                if error:
                    return JsonResponse({"error": error}, status=400)
            with connection.cursor() as cursor:
                cursor.execute("delete from curriculum.quiz_course_links where quiz_id = %s "
                               "and free_course_id is null and free_course_week_id is null", [quiz.id])
                for assignment in selected_assignments:
                    cursor.execute(
                        """
                        insert into curriculum.quiz_course_links (quiz_id, module_catalogue_id, week_id)
                        values (%s, %s, %s)
                        on conflict (quiz_id, module_catalogue_id) do nothing
                        """,
                        [quiz.id, assignment["moduleCatalogueId"], assignment["weekId"]],
                    )
                components_table = "components"
                if components_table:
                    if selected_ids:
                        placeholders = ", ".join(["%s"] * len(selected_ids))
                        cursor.execute(
                            f"""
                            delete from curriculum.quiz_component_links qcl
                            where qcl.quiz_id = %s
                              and exists (
                                select 1
                                from {_curriculum_table_name(components_table)} c
                                where c.id = qcl.component_id
                                  and coalesce(trim(c.module_catalogue_id), '') <> ''
                                  and c.module_catalogue_id not in ({placeholders})
                              )
                            """,
                            [quiz.id, *selected_ids],
                        )
                    else:
                        cursor.execute(
                            f"""
                            delete from curriculum.quiz_component_links qcl
                            where qcl.quiz_id = %s
                              and exists (
                                select 1
                                from {_curriculum_table_name(components_table)} c
                                where c.id = qcl.component_id
                              )
                            """,
                            [quiz.id],
                        )
            quiz.linked_courses = len(selected_ids)
            update_fields = ["linked_courses", "updated_at"]
            if len(selected_ids) == 1:
                selected_module_id = selected_ids[0]
                selected_module_name = str(selected_option_map.get(selected_module_id, {}).get("module") or "").strip()
                selected_week_id = str(selected_assignment_map.get(selected_module_id, {}).get("weekId") or "").strip()
                if quiz.module != selected_module_name:
                    quiz.module = selected_module_name
                    update_fields.append("module")
                if quiz.week_id != selected_week_id:
                    quiz.week_id = selected_week_id
                    update_fields.append("week_id")
            else:
                if quiz.module:
                    quiz.module = ""
                    update_fields.append("module")
                if quiz.week_id:
                    quiz.week_id = ""
                    update_fields.append("week_id")
            if requested_programme_id:
                if quiz.programme_id != requested_programme_id:
                    quiz.programme_id = requested_programme_id
                    update_fields.append("programme_id")
                resolved_programme_name = requested_programme_name or programme_name_map.get(requested_programme_id, "")
                if resolved_programme_name and quiz.programme != resolved_programme_name:
                    quiz.programme = resolved_programme_name
                    update_fields.append("programme")
            elif selected_ids and not quiz.programme_id:
                quiz.programme_id = (
                    str(selected_option_map.get(selected_ids[0], {}).get("programmeId") or "").strip()
                    or _match_programme_catalogue_id(quiz.programme, quiz.module, quiz.title)
                )
                if quiz.programme_id:
                    update_fields.append("programme_id")
                    resolved_programme_name = str(selected_option_map.get(selected_ids[0], {}).get("programme") or "").strip()
                    if resolved_programme_name and quiz.programme != resolved_programme_name:
                        quiz.programme = resolved_programme_name
                        update_fields.append("programme")
            quiz.save(update_fields=list(dict.fromkeys(update_fields)))
        programme = quiz.programme or _authoring_programme_map([quiz.programme_id]).get(str(quiz.programme_id or "").strip(), "")
        module_options = _quiz_module_options(quiz, include_all_programmes=True)

    selected_assignments = _selected_quiz_module_link_assignments(quiz, module_options)
    selected_ids = {assignment["moduleCatalogueId"] for assignment in selected_assignments}

    if quiz.linked_courses != len(selected_ids):
        quiz.linked_courses = len(selected_ids)
        if request.method == "PATCH":
            quiz.save(update_fields=["linked_courses", "updated_at"])

    quiz._linked_group_count = _distinct_assignment_group_count(module_options, selected_ids)

    return JsonResponse({
        "programme": programme or "",
        "selectedProgrammeId": str(quiz.programme_id or "").strip(),
        "selectedProgrammeName": programme or "",
        "linkType": "modules",
        "selectedIds": sorted(selected_ids),
        "selectedModuleCatalogueIds": sorted(selected_ids),
        "selectedAssignments": selected_assignments,
        "courses": [
            {**course, "selected": course["id"] in selected_ids}
            for course in module_options
        ],
        "quiz": _serialize_quiz(quiz),
    })
