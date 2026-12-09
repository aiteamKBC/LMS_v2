"""Learning-content storage names shared across apps.

On the new database every module, week and component the module builder saves
lives in the ordinary authoring tables. Free courses have their own tables and
API. The retired "native" free-course storage is not part of the new database,
so the names below state that behaviour directly and probe no schema.
"""
from .catalogue.infrastructure.storage_context import native_only, native_authoring_scope

from .catalogue.infrastructure.learning_read_routes import reset, read_table

from .catalogue.infrastructure.course_storage_reads import (
    course, free_read_table, free_rows, is_free_course_payload, read_sql, with_course_storage,
)

from .catalogue.infrastructure.course_storage_writes import refresh_totals, update, upsert


def creation_unavailable_response(payload):
    """Refuse a free course sent to the module-builder create endpoints.

    Free courses are created through their own API. The module tables never
    hold one, so this endpoint answers 503 and creates nothing.
    """
    if not is_free_course_payload(payload):
        return None
    from django.http import JsonResponse
    response = JsonResponse({
        'error': 'Free-course creation is temporarily unavailable. Please contact an administrator. '
                 'No course has been created.',
        'code': 'free_course_storage_not_ready',
    }, status=503)
    response['Cache-Control'] = 'no-store'
    return response


def convert_to_module(reference, placement):
    """Return False: no native course rows exist to materialise.

    The caller then places the existing module row, which is the only storage
    the new database has.
    """
    return False
