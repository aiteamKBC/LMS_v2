"""Read-only readiness check for the separately installed automation table."""
from django.db import connections

from .models import FeedbackQualityTicket


def automation_schema_ready(*, using='default'):
    connection = connections[using]
    if connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            cursor.execute('SELECT to_regclass(%s) IS NOT NULL',
                           [connection.ops.quote_name(FeedbackQualityTicket._meta.db_table)])
            return cursor.fetchone()[0]
    # The isolated feature runner provisions a plain in-memory SQLite table.
    return FeedbackQualityTicket._meta.db_table in connection.introspection.table_names()


def support_ticket_owner_sql(*, using='enrolment'):
    """``(expression, join)`` giving a support ticket's owner as an enrolment id.

    Quality ticket ownership is checked against ``FeedbackResponse.enrolment_id``;
    the new database keeps only ``learner_id`` on the ticket. One definition,
    owned by the ticket store: see learner_api.support_tickets.owner_enrolment_sql.
    """
    from learner_api.support_tickets import owner_enrolment_sql
    return owner_enrolment_sql(using=using)
