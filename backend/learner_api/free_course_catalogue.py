"""Learner/API compatibility projection of the canonical Free Course catalogue."""
from curriculum_api.catalogue.infrastructure import free_course_rows as free_course_catalogue

from .free_courses_view import INACTIVE_COURSE_STATUSES


def builder_free_courses(course_ids=None, *, include_content=True, include_archived_flag=False):
    """Return the established API shape from canonical course identities.

    ``moduleId`` is retained as an empty compatibility field. A canonical Free
    Course has no normal-module identity, so callers must use ``freeCourseId``.
    ``include_archived_flag`` adds ``archived`` for pickers: an archived course
    stays readable for learners already on it but must not be newly assigned.
    """
    if course_ids is not None:
        course_ids = list(dict.fromkeys(str(value) for value in course_ids if value))
        if not course_ids:
            return []
    columns = [
        "id", "course_name", "week_count", "component_count", "total_otjh",
    ]
    if include_content:
        columns.extend(["description", "cover_image_url"])
    if include_archived_flag:
        columns.append("status")
    rows = free_course_catalogue.courses(course_ids=course_ids, columns=columns)
    return [
        {
            "freeCourseId": str(row.get("id") or ""),
            "moduleId": "",
            "courseName": row.get("course_name") or "",
            "description": row.get("description") or "",
            "coverImageUrl": row.get("cover_image_url") or "",
            "weekCount": row.get("week_count") or 0,
            "activityCount": row.get("component_count") or 0,
            "hours": float(row.get("total_otjh") or 0),
            "weeks": [],
            **({"archived": str(row.get("status") or "").strip().lower() in INACTIVE_COURSE_STATUSES}
               if include_archived_flag else {}),
        }
        for row in rows
    ]
