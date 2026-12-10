"""Free-course storage entry points kept for their many importers.

The new database stores every authoring row in the ordinary tables; free
courses have their own API (free_course_* modules). The retired "native"
storage (content_ref/authoring_data on free_courses) does not exist there, so
these names now state the new-database behaviour directly, with no schema probe.
"""
from .learning_read_routes import read_table


def is_free_course_payload(payload):
    return isinstance(payload, dict) and (
        payload.get('isFreeCourse') is True
        or payload.get('sourceType', payload.get('source_type')) == 'free_course'
    )


def with_course_storage(function):
    """Ordinary storage owns every module, so no per-course routing is needed."""
    return function


def read_sql(statement, db=None):
    """Shared content SELECTs already name their physical tables."""
    return statement


def free_read_table(table):
    return read_table(table)


def course(reference, *, lock=False):
    """No module reference is a native free course on the new database."""
    return None


def free_rows(table, where, params):
    return []
