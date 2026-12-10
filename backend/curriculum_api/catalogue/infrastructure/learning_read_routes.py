"""Physical read-table naming for shared curriculum readers.

The new database has no native free-course storage: no learning_* or
free_authoring_* views and no content_ref/authoring_data columns. Every read
goes to the physical table. Migrations 0082 and 0088-0091 keep their own
helpers in free_course_native_schema; nothing here serves them.
"""
from django.db import connection
from curriculum_api.canonical_read_sql import ksb_physical_table


def reset():
    """Nothing is cached. Kept because migration 0082 calls it after cutover."""


def read_table(table, db=connection):
    name = ksb_physical_table(table)
    return f'"curriculum"."{name}"' if db.vendor == 'postgresql' else db.ops.quote_name(name)
