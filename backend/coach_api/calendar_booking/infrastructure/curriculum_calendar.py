"""The curriculum delivery calendar, as coach booking reads it.

Coach booking refuses a day the curriculum does not deliver on (a bank holiday,
say). That rule belongs to the curriculum; this module is the one place the
coach context reaches it, so booking code depends on a coach module rather
than on the coach_api.views facade.
"""
from curriculum_api.catalogue.infrastructure.catalogue_sources import england_non_delivery_reason  # noqa: F401
