"""Read existing coach projections during the shared read-model migration.

Only the requested coach scopes are read. This module never builds a dashboard,
enqueues work or starts a worker; missing projections remain missing.
"""
from django.db import connections, router

# Historical read compatibility does not require the retired Django model.
# Query this fixed relation only when it still exists in the bound database.
LEGACY_TABLE = 'Coach"."coach_dashboard_snapshot'


def dashboard_projection_sql(coach_emails):
    """Return (database, SELECT SQL, parameters), preferring the shared source."""
    from coach_api.read_model import MODEL_KEY, SCOPE_TYPE
    from coach_api.services.dashboard.service import CoachDashboardService
    from read_models.models import ReadModel

    database = router.db_for_read(ReadModel) or 'default'
    connection = connections[database]
    shared_table = connection.ops.quote_name(ReadModel._meta.db_table)
    legacy_table = connection.ops.quote_name(LEGACY_TABLE)
    emails = sorted(coach_emails)
    empty = "SELECT NULL::text AS email, '{}'::jsonb AS payload, NULL::timestamptz AS refreshed_at, NULL::smallint AS schema_version WHERE FALSE"
    if not emails:
        return database, empty, []
    # Fixed relation names, not a scan of application records. Retired legacy
    # tables must not break a current dev database, or the reverse.
    with connection.cursor() as cursor:
        cursor.execute('SELECT to_regclass(%s), to_regclass(%s)', [shared_table, legacy_table])
        shared_exists, legacy_exists = cursor.fetchone()
    selects, params = [], []
    if shared_exists:
        selects.append(f"""SELECT lower(trim(scope_id)) AS email, payload, refreshed_at, schema_version, 0 AS priority
            FROM {shared_table}
            WHERE model_key = %s AND scope_type = %s AND schema_version = %s
              AND status = 'ready' AND lower(trim(scope_id)) = ANY(%s)""")
        params.extend([MODEL_KEY, SCOPE_TYPE, CoachDashboardService.SCHEMA_VERSION, emails])
    if legacy_exists:
        selects.append(f"""SELECT lower(trim(owner_email)) AS email, payload, refreshed_at, schema_version, 1 AS priority
            FROM {legacy_table} WHERE lower(trim(owner_email)) = ANY(%s)""")
        params.append(emails)
    if not selects:
        return database, empty, []
    sql = f"""SELECT DISTINCT ON (email) email, payload, refreshed_at, schema_version
        FROM ({' UNION ALL '.join(selects)}) AS projections
        ORDER BY email, priority, refreshed_at DESC"""
    return database, sql, params
