"""Read the shared curriculum generation without importing scheduling composition."""
from curriculum_api.catalogue.infrastructure.cache_epochs import read_shared_curriculum_epoch_row
from curriculum_api.catalogue.infrastructure.database_reads import fetch_all, quote_ident, table_name
from curriculum_api.catalogue.infrastructure.runtime_state import CURRICULUM_EPOCH_TABLE


def calendar_read_generation():
    """Preserve the existing epoch read; the consumer owns safe cache bypass.

    No provisioning, polling or fallback is introduced here. Invalidation still
    depends on writers publishing the shared epoch after their changes.
    """
    return read_shared_curriculum_epoch_row(
        CURRICULUM_EPOCH_TABLE=CURRICULUM_EPOCH_TABLE,
        fetch_all=fetch_all, quote_ident=quote_ident, table_name=table_name,
    )
