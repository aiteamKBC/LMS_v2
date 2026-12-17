from django.db import models


class ExistingPostgresIndex(models.Index):
    """Describe an existing PostgreSQL index without shortening its real name."""

    max_name_length = 63
