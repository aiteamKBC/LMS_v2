"""The coach logger.

Every coach module logs under the name views.py always used, so log routing,
filters and ``assertLogs("coach_api.views")`` keep working after the split.
"""
import logging

logger = logging.getLogger("coach_api.views")
