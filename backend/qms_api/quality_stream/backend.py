"""Django entry point for on-demand Quality Hub video delivery."""
from contextlib import contextmanager

from django.conf import settings
from django.db import connections
from psycopg import Connection

from .client import BunnyClient, StreamError
from .service import StreamService


def require_stream_schema(db):
    # Check only catalog metadata. This integration never creates or migrates the schema.
    if not db.execute("""
        SELECT to_regclass('quality_hub.quality_streamvideo') IS NOT NULL
           AND to_regclass('quality_hub.quality_videoclip') IS NOT NULL
           AND to_regclass('quality_hub.quality_recording') IS NOT NULL
           AND to_regprocedure('quality_hub.qh_stream_category(text,uuid)') IS NOT NULL
    """).fetchone()[0]:
        raise StreamError('quality_hub_stream_schema_missing')


@contextmanager
def delivery_service(*, authorize, open_media):
    """The calling service supplies trusted permission and exact-revision file resolvers."""
    if getattr(settings, 'INTEGRATIONS_TEST_MODE', True):
        raise StreamError('external_stream_disabled')
    db = connections['default']
    if db.vendor != 'postgresql' or db.in_atomic_block or not db.get_autocommit():
        raise StreamError('dedicated_autocommit_connection_required')
    if db.settings_dict.get('OPTIONS', {}).get('assume_role'):
        raise StreamError('dedicated_connection_role_required')
    client = BunnyClient.from_env()
    try:
        # Never close or commit the Django request connection. A standalone connection
        # persists the reservation before any outbound write.
        params = db.get_connection_params().copy()
        params.pop('cursor_factory', None)
        params.pop('row_factory', None)
        params.update(autocommit=True, application_name='quality_hub_stream')
        with Connection.connect(**params) as dedicated:
            require_stream_schema(dedicated)
            yield StreamService(dedicated, authorize=authorize, open_media=open_media, client=client)
    finally:
        client.close()
