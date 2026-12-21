"""Curriculum groups, as coach attendance reads them.

Group rows (programme, delivery, membership) belong to the curriculum; this
module is the one place coach attendance reaches them, so attendance code
depends on a coach module rather than on the coach_api.views facade.
"""
from curriculum_api.catalogue.infrastructure.authoring_runtime import authoring_fetch_all  # noqa: F401
from curriculum_api.catalogue.infrastructure.authoring_schema_runtime import GROUPS_TABLE  # noqa: F401
