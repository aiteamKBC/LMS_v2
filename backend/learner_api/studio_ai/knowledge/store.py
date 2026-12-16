"""SQL access through the existing Django connection; never configures a database."""
import json
from django.db import connections, transaction


def decoded(value):
    return json.loads(value) if isinstance(value, str) else value


class Store:
    def __init__(self, using='enrolment'):
        self.using = using

    def atomic(self):
        return transaction.atomic(using=self.using)

    def rows(self, sql, params=()):
        with connections[self.using].cursor() as cursor:
            cursor.execute(sql, params)
            if not cursor.description:
                return []
            keys = [column[0] for column in cursor.description]
            return [dict(zip(keys, row)) for row in cursor.fetchall()]

    def one(self, sql, params=()):
        rows = self.rows(sql, params)
        return rows[0] if rows else None

    def revision(self, source):
        row = self.one('SELECT studio_knowledge.source_revision(%s,%s,%s) AS value',
            [source['module_id'], source['week_id'], source.get('component_id')])
        return bytes(row['value']) if row and row['value'] is not None else None
