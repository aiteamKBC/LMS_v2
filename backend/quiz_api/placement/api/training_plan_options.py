"""Training-plan programme options for the quiz editor.

Moved from quiz_api/views.py unchanged; views re-exports it.
"""
import logging

from curriculum_api.canonical_read_sql import current_status_sql
from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from quiz_api.placement.domain.placement_values import _is_placeholder_training_value

logger = logging.getLogger('quiz_api.views')


@require_http_methods(["GET"])
def training_plan_options(request):
    rows = []
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                select
                  p.name as programme_name,
                  m.title,
                  m.programme_id,
                  null::integer as training_plan_id,
                  m.module_catalogue_id
                from curriculum.modules m
                join curriculum.programmes p on p.programme_id = m.programme_id
                where coalesce(trim(p.name), '') <> ''
                  and coalesce(trim(m.title), '') <> ''
                  and {current_status_sql('m')}
                  and {current_status_sql('p')}
                order by p.name, m.title
                """
            )
            rows = cursor.fetchall()
    except DatabaseError:
        logger.exception("quiz_api training_plan_options: database read failed")
        raise

    programmes = []
    modules_by_programme = {}
    seen_programmes = set()
    for programme, module_name, programme_id, training_plan_id, module_catalogue_id in rows:
        if _is_placeholder_training_value(programme) or _is_placeholder_training_value(module_name):
            continue
        if programme not in seen_programmes:
            programmes.append({"value": programme, "label": programme})
            seen_programmes.add(programme)
        modules_by_programme.setdefault(programme, []).append({
            "value": module_name,
            "label": module_name,
            "programmeId": programme_id,
            "trainingPlanId": training_plan_id,
            "moduleId": module_catalogue_id or "",
            "moduleCatalogueId": module_catalogue_id or "",
        })

    return JsonResponse({
        "programmes": programmes,
        "modulesByProgramme": modules_by_programme,
    })
