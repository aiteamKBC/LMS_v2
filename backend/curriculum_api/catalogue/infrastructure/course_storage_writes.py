"""Free-course write ports kept for the authoring write composition.

On the new database the ordinary authoring tables own every row the module
builder saves, so these ports never take a write. Free courses are written by
their own API (free_course_catalogue_store and related modules).
"""


def upsert(table, values):
    """Return None: ordinary storage owns the row."""
    return None


def update(table, where, params, values):
    return []


def refresh_totals(reference):
    """Week/course totals belong to the free-course API, not the module builder."""
