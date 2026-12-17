"""Which database alias holds learner data, and whether two aliases are the same database."""

from django.conf import settings
from django.db import router
from learner_api.models import LearnerProfile


def get_learner_db_alias() -> str:
    return router.db_for_read(LearnerProfile) or "default"


def _same_database(first: str, second: str) -> bool:
    a, b = settings.DATABASES.get(first) or {}, settings.DATABASES.get(second) or {}
    return all(a.get(key) == b.get(key) for key in ("ENGINE", "NAME", "HOST", "PORT"))
