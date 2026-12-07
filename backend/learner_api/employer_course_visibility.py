"""Employer-only catalogue classification, including retained import identities."""
from curriculum_api.canonical_read_sql import current_status_sql


def free_course_module_sql(db):
    """Canonical free-course predicate for a module aliased as ``m``."""
    # The MM import retained the original module in the ordinary catalogue.
    # Its canonical free-course ID records that origin.  Native builder copies
    # carry source_type/source_id directly; never infer ownership by title.
    return f"""(m.source_type = 'free_course' OR EXISTS (
        SELECT 1 FROM curriculum.free_courses f
        WHERE {current_status_sql('f')}
          AND (
            (m.source_type IN ('free_course', 'module_authoring') AND f.id = m.source_id)
            OR f.id = 'FREECOURSE-MM-' || m.module_catalogue_id
          )
    ))"""
